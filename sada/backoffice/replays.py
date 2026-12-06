"""Replays missing from the schedule: a planned session whose time has passed, with no live and no video.

A recurring entry (« every Saturday ») is not stored day by day. Its occurrences are computed from the
entry (`sada.events`, the same rules the engine plays), and only the ones that left the ordinary course are
written, in `event_occurrences`:

- `missing`  : the time has passed and nothing was recorded for it: a video is waiting to be imported;
- `skipped`  : marked as not held (cancelled, speaker absent): no longer reported;
- `imported` : a video was attached to it (`run_id`).

No row means « nothing to say about that day », so the table stays small whatever the recurrence.

`sweep` is the single marking pass: the one-off retroactive run (every occurrence since the entry was created)
and the periodic check are the same call, idempotent. An occurrence is covered when a session planned by the
programme (`khutbas.planned` = « HH:MM », or a run on disk not imported yet) exists for that day and that kind;
a free video import is not planned, so it never covers one by itself: it is offered the sessions of its day.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

from sqlalchemy import delete, select, update

from .. import events as events_mod
from .. import runs
from ..i18n import _
from . import db, events_store, orm, prayer_times
from .models import EventOccurrence, Khutba

KINDS = ("dars", "conference")
MISSING, SKIPPED, IMPORTED = "missing", "skipped", "imported"
#: A session is only missing once its time plus this duration (its `max_min`, else this one) plus a grace has passed.
DEFAULT_LENGTH_MIN = 90.0
GRACE_MIN = 30.0
#: Never walk back further than this from an entry's creation (a safeguard, not a rule).
MAX_DAYS = 800
_PLANNED_RE = re.compile(r"^\d{2}:\d{2}$")


@dataclass(frozen=True)
class Occurrence:
    uid: str
    day: dt.date
    kind: str
    starts: dt.datetime | None  # None: relative to a prayer whose time is unknown that day
    title: str
    speaker: str
    series: str
    session: int | None
    deadline: dt.datetime


def local_now(mosque: dict) -> dt.datetime:
    """Wall-clock time of the mosque (naive: the programme is expressed in it)."""
    try:
        return dt.datetime.now(db.timezone(mosque)).replace(tzinfo=None)
    except Exception:  # noqa: BLE001 — unknown timezone: machine time
        return dt.datetime.now()


def _created(raw: dict) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(raw.get("created") or "")[:10])
    except ValueError:
        return None


def _days_times(conn, mosque: dict, first: dt.date, last: dt.date) -> dict[dt.date, dict]:
    """Prayer times of each day of the range, as the schedule reads them (empty when the source has none)."""
    try:
        return {d: dict(f) for d, f in prayer_times.effective_days(conn, mosque, first, last)}
    except Exception:  # noqa: BLE001 — no timetable: relative sessions fall back on the end of the day
        return {}


def occurrences(conn, mosque: dict, items: list[dict], now: dt.datetime) -> list[Occurrence]:
    """Every occurrence of the programme entries whose deadline has passed, from each entry's creation."""
    today = now.date()
    plan: list[tuple[events_mod.Event, dt.date]] = []
    for i, raw in enumerate(items):
        try:
            ev = events_mod.parse(raw, i)
        except ValueError:
            continue
        created = _created(raw)
        if ev.kind not in KINDS or not ev.publish or created is None:
            continue
        plan.append((ev, max(created, today - dt.timedelta(days=MAX_DAYS))))
    if not plan:
        return []
    needs_times = any(ev.recurrence and ev.recurrence.after for ev, _ in plan)
    times = _days_times(conn, mosque, min(f for _, f in plan), today) if needs_times else {}
    out = []
    for ev, first in plan:
        day = first
        while day <= today:
            if ev.occurs_on(day):
                starts = ev.starts_on(day, times.get(day))
                length = ev.max_min or DEFAULT_LENGTH_MIN
                base = starts or dt.datetime.combine(day, dt.time(23, 59))
                deadline = base + dt.timedelta(minutes=length + GRACE_MIN)
                if deadline <= now:
                    out.append(
                        Occurrence(ev.uid, day, ev.kind, starts, ev.title, ev.speaker, ev.series, ev.session, deadline)
                    )
            day += dt.timedelta(days=1)
    return out


def _clock(value: str | None) -> int | None:
    if not value or not _PLANNED_RE.match(value):
        return None
    return int(value[:2]) * 60 + int(value[3:])


def _planned_sessions(conn, mosque: dict, days: set[dt.date]) -> dict[tuple[dt.date, str], list[int | None]]:
    """Sessions the programme planned on those days: {(day, kind): [minute of the day, ...]}, from the database
    and from runs not imported yet (a live just ended, a pipeline still working)."""
    found: dict[tuple[dt.date, str], list[int | None]] = {}
    if not days:
        return found
    keys = [d.isoformat() for d in days]
    stmt = select(Khutba.date, Khutba.kind, Khutba.planned).where(
        Khutba.mosque_id == mosque["id"], Khutba.date.in_(keys)
    )
    seen_runs = set()
    for date, kind, planned in conn.execute(stmt):
        if _clock(planned) is not None or (planned or "").startswith("studio@"):
            found.setdefault((dt.date.fromisoformat(date), kind or "khutba"), []).append(_clock(planned))
    seen_runs.update(
        r for (r,) in conn.execute(select(Khutba.run_id).where(Khutba.mosque_id == mosque["id"], Khutba.date.in_(keys)))
    )
    state = db.mosque_dirs(mosque)["state"]
    if state.is_dir():
        for rd in state.iterdir():
            if (
                not runs.RUN_RE.match(rd.name)
                or rd.name in seen_runs
                or dt.date.fromisoformat(runs.run_date(rd.name)) not in days
            ):
                continue
            try:
                data = runs.load(rd / runs.SESSIONS)
            except (OSError, ValueError):
                continue
            for s in data.get("sessions", []):
                if _clock(s.get("planned")) is not None and s.get("source") != "import" and runs.produces_content(s):
                    day = dt.date.fromisoformat(runs.run_date(rd.name))
                    found.setdefault((day, s.get("kind") or "khutba"), []).append(_clock(s.get("planned")))
    return found


def _covered(occs: list[Occurrence], planned: dict[tuple[dt.date, str], list[int | None]]) -> set[tuple[str, dt.date]]:
    """Pairs each planned session with the closest occurrence of its day and kind (one session covers one)."""
    covered: set[tuple[str, dt.date]] = set()
    groups: dict[tuple[dt.date, str], list[Occurrence]] = {}
    for o in occs:
        groups.setdefault((o.day, o.kind), []).append(o)
    for key, group in groups.items():
        free = sorted(group, key=lambda o: o.starts or dt.datetime.max)
        for minute in planned.get(key, []):
            if not free:
                break

            def gap(o: Occurrence, minute=minute) -> int:
                if minute is None or o.starts is None:
                    return 0
                return abs(o.starts.hour * 60 + o.starts.minute - minute)

            best = min(free, key=gap)
            free.remove(best)
            covered.add((best.uid, best.day))
    return covered


def sweep(conn, mosque: dict, now: dt.datetime | None = None, log=None) -> dict:
    """Marks every uncovered past occurrence as `missing` (idempotent). A `missing` row whose session has since
    been covered (late import of the live) is cleared. Entries without a creation date get today's."""
    now = now or local_now(mosque)
    items = events_store.read(conn, mosque["id"])
    stamped = False
    for raw in items:
        if raw.get("created") is None and str(raw.get("kind", "dars")).lower() in KINDS:
            raw["created"] = now.date().isoformat()
            stamped = True
    if stamped:  # no retroactivity without a known creation date: the migration gave one to the former entries
        events_store.write(conn, mosque["id"], items)
    occs = occurrences(conn, mosque, items, now)
    covered = _covered(occs, _planned_sessions(conn, mosque, {o.day for o in occs}))
    known = {
        (r.event_uid, r.day): r
        for r in conn.scalars(select(EventOccurrence).where(EventOccurrence.mosque_id == mosque["id"]))
    }
    stamp = db.now_iso()
    marked = cleared = 0
    for o in occs:
        row = known.get((o.uid, o.day.isoformat()))
        if (o.uid, o.day) in covered:
            if row is not None and row.status == MISSING:
                conn.execute(delete(EventOccurrence).where(EventOccurrence.id == row.id))
                cleared += 1
        elif row is None:
            conn.add(
                EventOccurrence(
                    mosque_id=mosque["id"],
                    event_uid=o.uid,
                    day=o.day.isoformat(),
                    status=MISSING,
                    created_at=stamp,
                    updated_at=stamp,
                )
            )
            marked += 1
    orm.done(conn)
    if log and (marked or cleared):
        log(f"replays: {marked} missing marked, {cleared} cleared")
    return {"marked": marked, "cleared": cleared, "checked": len(occs)}


# ------------------------------------------------------------------ reading and actions


def _event_index(conn, mosque_id: int) -> dict[str, events_mod.Event]:
    out = {}
    for i, raw in enumerate(events_store.read(conn, mosque_id)):
        try:
            ev = events_mod.parse(raw, i)
        except ValueError:
            continue
        out[ev.uid] = ev
    return out


def pending(conn, mosque: dict, day: dt.date | None = None) -> list[dict]:
    """Sessions waiting for their replay (`missing`), oldest first; optionally those of one day."""
    where = [EventOccurrence.mosque_id == mosque["id"], EventOccurrence.status == MISSING]
    if day is not None:
        where.append(EventOccurrence.day == day.isoformat())
    index = _event_index(conn, mosque["id"])
    out = []
    for r in conn.scalars(select(EventOccurrence).where(*where).order_by(EventOccurrence.day, EventOccurrence.id)):
        ev = index.get(r.event_uid)
        if ev is None:
            continue
        d = dt.date.fromisoformat(r.day)
        starts = ev.starts_on(d)  # a time relative to a prayer is not known here: the day is enough
        out.append(
            {
                "key": f"{r.event_uid}@{r.day}",
                "event": r.event_uid,
                "day": r.day,
                "time": starts.strftime("%H:%M") if starts else "",
                "kind": ev.kind,
                "kind_label": events_mod.kind_label(ev.kind),
                "title": ev.title,
                "speaker": ev.speaker,
                "series": ev.series,
                "session": ev.session,
            }
        )
    return out


def _row(conn, mosque_id: int, uid: str, day: str):
    return conn.scalar(
        select(EventOccurrence).where(
            EventOccurrence.mosque_id == mosque_id, EventOccurrence.event_uid == uid, EventOccurrence.day == day
        )
    )


def set_status(conn, mosque_id: int, uid: str, day: str, status: str, run_id: str = "") -> bool:
    """Moves an occurrence to `status`; False when there is no such row (nothing to change)."""
    row = _row(conn, mosque_id, uid, day)
    if row is None:
        return False
    conn.execute(
        update(EventOccurrence)
        .where(EventOccurrence.id == row.id)
        .values(status=status, run_id=run_id, updated_at=db.now_iso())
    )
    orm.done(conn)
    return True


def skip_many(conn, mosque_id: int, uid: str, until: str = "") -> int:
    """« Not held » for every missing occurrence of an entry (up to `until`, inclusive): a long series that was
    entered after the fact does not have to be cleared one session at a time."""
    where = [
        EventOccurrence.mosque_id == mosque_id,
        EventOccurrence.event_uid == uid,
        EventOccurrence.status == MISSING,
    ]
    if until:
        where.append(EventOccurrence.day <= until)
    n = len(conn.scalars(select(EventOccurrence.id).where(*where)).all())
    conn.execute(update(EventOccurrence).where(*where).values(status=SKIPPED, updated_at=db.now_iso()))
    orm.done(conn)
    return n


class ReplayRefused(ValueError):
    """The requested attachment cannot be made (several sessions, unknown key, session not waiting)."""


def check_attachable(conn, mosque_id: int, value: str) -> str:
    """`uid@YYYY-MM-DD` of the one session a video is the replay of; '' when none is asked. A list, a malformed
    key, or a session that is not waiting (already imported, marked not held, unknown) is refused."""
    value = (value or "").strip()
    if not value:
        return ""
    if "," in value:
        raise ReplayRefused(_("A video can be attached to one session at most."))
    uid, sep, day = value.partition("@")
    row = _row(conn, mosque_id, uid, day) if sep else None
    if row is None or row.status != MISSING:
        raise ReplayRefused(_("This session is not waiting for its replay."))
    return value


def metadata(conn, mosque_id: int, key: str) -> dict:
    """What the import form would have asked for, taken from the planning: type, title, speaker, series, session
    number and the day of the occurrence. A session attached to a video is described by the schedule, never by the client."""
    uid, _sep, day = key.partition("@")
    ev = _event_index(conn, mosque_id).get(uid)
    if ev is None:
        raise ReplayRefused(_("This session is not waiting for its replay."))
    return {
        "kind": ev.kind,
        "title": ev.title,
        "speaker": ev.speaker,
        "series": ev.series,
        "session_no": "" if ev.session is None else str(ev.session),
        "date": day,
    }


def attach(conn, mosque_id: int, key: str, run_id: str) -> bool:
    """Attaches a video (its run) to the session `uid@YYYY-MM-DD` if it still waits for its replay: a session
    already imported never takes a second video."""
    uid, _sep, day = key.partition("@")
    row = _row(conn, mosque_id, uid, day)
    return row is not None and row.status == MISSING and set_status(conn, mosque_id, uid, day, IMPORTED, run_id)


def forget_event(conn, mosque_id: int, uid: str) -> None:
    conn.execute(
        delete(EventOccurrence).where(EventOccurrence.mosque_id == mosque_id, EventOccurrence.event_uid == uid)
    )
    orm.done(conn)
