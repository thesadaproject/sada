"""Replays missing from the schedule: a planned session whose time has passed, with no live and no video.

A recurring entry (« every Saturday ») is not stored day by day. Its occurrences are computed from the
entry (`sada.events`, the same rules the engine plays), and only the ones that left the ordinary course are
written, in `event_occurrences`:

- `missing`  : the time has passed and nothing was recorded for it: a video is waiting to be imported;
- `skipped`  : marked as not held (cancelled, speaker absent): no longer reported;
- `imported` : a video was attached to it (`run_id`; empty while the upload is being received).

No row means « nothing to say about that day », so the table stays small whatever the recurrence.

`sweep` is the single marking pass. It never writes the schedule: an entry carries the timestamp `created`
(set when it is entered or when its days change, and by the migration for former entries), and only the
occurrences that start after it can be missing. The first pass of the server, the command line and the
« check now » button look back to each entry's `created` stamp (for former entries: the mosque's go-live day, see
the migration), capped by `MAX_DAYS` as a technical guard; the periodic pass only looks at the last `RECENT_DAYS`. It commits only
when it wrote something.

An occurrence is covered when a session planned by the programme (`khutbas.planned` = « HH:MM », or a run on
disk not imported yet) exists for that day and that kind; a free video import is not planned, so it never
covers one by itself: it is offered the sessions of its day.

State changes are single `UPDATE ... WHERE status = ?` statements whose row count is checked: two requests
racing for the same session cannot both win.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .. import events as events_mod
from .. import runs
from ..i18n import _
from . import db, events_store, orm, prayer_times, traitement
from .jobs import JobStatus
from .models import EventOccurrence, Khutba

logger = logging.getLogger("sada.replays")

KINDS = ("dars", "conference")
MISSING, SKIPPED, IMPORTED = "missing", "skipped", "imported"
#: A session is only missing once its time plus this duration (its `max_min`, else this one) plus a grace has passed.
DEFAULT_LENGTH_MIN = 90.0
GRACE_MIN = 30.0
#: Technical guard only: the retroactive pass starts at an entry's `created` stamp, never further back than this.
MAX_DAYS = 800
#: How far back the periodic pass (every minute) looks.
RECENT_DAYS = 3
#: How far back the periodic pass looks for lost videos (a failed processing shows hours later, not months).
RECENT_LOST_DAYS = 14
#: A reservation still empty after this long is an upload that died: the session is released.
STALE_RESERVATION = dt.timedelta(days=2)
_PLANNED_RE = re.compile(r"^\d{2}:\d{2}$")


class SweepError(Exception):
    """The pass cannot tell what is missing (invalid time zone...): nothing is marked this turn."""


@dataclass(frozen=True)
class Occurrence:
    uid: str
    day: dt.date
    kind: str
    starts: dt.datetime
    deadline: dt.datetime


def local_now(mosque: dict) -> dt.datetime:
    """Wall-clock time of the mosque (naive: the programme is expressed in it). An invalid time zone raises: the
    sweep must not guess what day it is."""
    key = (mosque.get("timezone") or "").strip()
    try:
        return dt.datetime.now(ZoneInfo(key)).replace(tzinfo=None)
    except Exception as e:  # noqa: BLE001 — unknown key, bad value, missing tz database
        raise SweepError(f"invalid time zone {key!r} for mosque {mosque.get('slug')!r}: {e}") from e


def stamp(mosque: dict) -> str:
    """Timestamp (mosque's local time, seconds) written in `created`. Lenient: an entry can always be saved."""
    return dt.datetime.now(db.timezone(mosque)).replace(tzinfo=None, microsecond=0).isoformat()


def _created(raw: dict) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(raw.get("created") or "").strip()).replace(tzinfo=None)
    except ValueError:
        return None


def _days_times(conn, mosque: dict, first: dt.date, last: dt.date) -> dict[dt.date, dict] | None:
    """Prayer times of each day of the range as the schedule reads them; None when they cannot be read."""
    try:
        return {d: dict(f) for d, f in prayer_times.effective_days(conn, mosque, first, last)}
    except Exception:  # noqa: BLE001
        logger.exception("replays: prayer times unreadable for %s", mosque.get("slug"))
        return None


def occurrences(
    conn, mosque: dict, items: list[dict], now: dt.datetime, window_days: int
) -> tuple[list[Occurrence], set[tuple[str, str]], set[str]]:
    """(past occurrences, undetermined (uid, day) pairs, uids without a creation stamp).

    An occurrence counts when it starts after the entry's `created` stamp and its deadline has passed. A time
    relative to a prayer whose time is not known that day is undetermined: it is neither marked nor cleared."""
    today = now.date()
    floor = today - dt.timedelta(days=window_days)
    plan: list[tuple[events_mod.Event, dt.datetime, dt.date]] = []
    unstamped: set[str] = set()
    for i, raw in enumerate(items):
        try:
            ev = events_mod.parse(raw, i)
        except ValueError:
            continue
        if ev.kind not in KINDS or not ev.publish:
            continue
        created = _created(raw)
        if created is None:
            unstamped.add(ev.uid)
            continue
        plan.append((ev, created, max(created.date(), floor)))
    out: list[Occurrence] = []
    undetermined: set[tuple[str, str]] = set()
    if not plan:
        return out, undetermined, unstamped
    times: dict[dt.date, dict] | None = {}
    if any(ev.recurrence and ev.recurrence.after for ev, _c, _f in plan):
        times = _days_times(conn, mosque, min(f for _e, _c, f in plan), today)
    for ev, created, first in plan:
        relative = bool(ev.recurrence and ev.recurrence.after and ev.date is None)
        day = first
        while day <= today:
            if ev.occurs_on(day):
                day_times = (times or {}).get(day)
                starts = ev.starts_on(day, day_times) if (not relative or day_times) else None
                if starts is None:
                    undetermined.add((ev.uid, day.isoformat()))
                else:
                    deadline = starts + dt.timedelta(minutes=(ev.max_min or DEFAULT_LENGTH_MIN) + GRACE_MIN)
                    if starts >= created and deadline <= now:  # a session entered after its slot is never missing
                        out.append(Occurrence(ev.uid, day, ev.kind, starts, deadline))
            day += dt.timedelta(days=1)
    return out, undetermined, unstamped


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
    stmt = select(Khutba.date, Khutba.kind, Khutba.planned, Khutba.run_id).where(
        Khutba.mosque_id == mosque["id"], Khutba.date.in_(keys)
    )
    seen_runs = set()
    for date, kind, planned, run_id in conn.execute(stmt):
        seen_runs.add(run_id)
        if _clock(planned) is not None or (planned or "").startswith("studio@"):
            found.setdefault((dt.date.fromisoformat(date), kind or "khutba"), []).append(_clock(planned))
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
        free = sorted(group, key=lambda o: o.starts)
        for minute in planned.get(key, []):
            if not free:
                break

            def gap(o: Occurrence, minute=minute) -> int:
                if minute is None:
                    return 0
                return abs(o.starts.hour * 60 + o.starts.minute - minute)

            best = min(free, key=gap)
            free.remove(best)
            covered.add((best.uid, best.day))
    return covered


def _insert_ignore(conn, **values) -> int:
    """INSERT ... ON CONFLICT DO NOTHING on the occurrence's unique key; the number of rows written (0 or 1)."""
    insert = pg_insert if conn.get_bind().dialect.name == "postgresql" else sqlite_insert
    stmt = (
        insert(EventOccurrence)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["mosque_id", "event_uid", "day"])
        .returning(EventOccurrence.id)
    )
    # Not `rowcount`: PostgreSQL (psycopg) reports -1 for an ON CONFLICT insert, which made the log say « -4 ».
    return len(conn.execute(stmt).all())


def _delete_missing(conn, ids: list[int]) -> int:
    """Deletes rows by id, only if they are still `missing` (a concurrent import or « not held » wins)."""
    if not ids:
        return 0
    res = conn.execute(delete(EventOccurrence).where(EventOccurrence.id.in_(ids), EventOccurrence.status == MISSING))
    return res.rowcount or 0


def _release_lost(conn, mosque: dict, dry_run: bool, days: int) -> int:
    """`imported` rows whose video is gone (run removed, processing failed) or whose upload died go back to
    `missing`: the session is waiting for a replay again."""
    now = dt.datetime.now(dt.UTC)
    recent = (now - dt.timedelta(days=days)).isoformat(timespec="seconds")
    stale = (now - STALE_RESERVATION).isoformat(timespec="seconds")
    state = db.mosque_dirs(mosque)["state"]
    lost: list[tuple[int, str]] = []
    rows = conn.execute(
        select(EventOccurrence.id, EventOccurrence.run_id, EventOccurrence.updated_at).where(
            EventOccurrence.mosque_id == mosque["id"],
            EventOccurrence.status == IMPORTED,
            EventOccurrence.updated_at >= recent,
        )
    ).all()
    for row_id, run_id, updated in rows:
        if not run_id:
            if updated < stale:
                lost.append((row_id, run_id))
            continue
        rd = state / run_id
        failed = traitement.lire(conn, mosque, run_id).get("0", {}).get("etat") == JobStatus.FAILED.value
        if not rd.is_dir() or failed:
            lost.append((row_id, run_id))
    n = 0
    for row_id, run_id in lost:
        if dry_run:
            n += 1
            continue
        res = conn.execute(
            update(EventOccurrence)
            .where(EventOccurrence.id == row_id, EventOccurrence.status == IMPORTED, EventOccurrence.run_id == run_id)
            .values(status=MISSING, run_id="", updated_at=db.now_iso())
        )
        n += res.rowcount or 0
    return n


def sweep(
    conn, mosque: dict, now: dt.datetime | None = None, *, full: bool = True, dry_run: bool = False, log=None
) -> dict:
    """Marks every uncovered past occurrence as `missing` (idempotent). Rows whose session has since been covered
    (late import of the live), whose entry no longer produces them, or whose video is lost are cleaned up.

    `full` looks back to each entry's creation (first pass, command line, button), otherwise `RECENT_DAYS`. `dry_run`
    only counts. Never writes the schedule; commits only when something was written; an invalid time zone is
    logged and nothing is marked. Returns the counts (and `error` when the pass could not run)."""
    result = {"marked": 0, "cleared": 0, "removed": 0, "released": 0, "checked": 0}
    try:
        now = now or local_now(mosque)
        _sweep(conn, mosque, now, full, dry_run, result)
    except SweepError as e:
        logger.error("replays: %s", e)
        result["error"] = str(e)
        return result
    except Exception:
        conn.rollback()
        raise
    if log and not dry_run and any(result[k] for k in ("marked", "cleared", "removed", "released")):
        log(
            f"replays: {result['marked']} missing marked, {result['cleared'] + result['removed']} cleared, {result['released']} released"
        )
    return result


def _sweep(conn, mosque: dict, now: dt.datetime, full: bool, dry_run: bool, result: dict) -> None:
    mid = mosque["id"]
    window = MAX_DAYS if full else RECENT_DAYS
    days = MAX_DAYS if full else RECENT_LOST_DAYS
    items = events_store.read(conn, mid)
    occs, undetermined, unstamped = occurrences(conn, mosque, items, now, window)
    covered = _covered(occs, _planned_sessions(conn, mosque, {o.day for o in occs}))
    since = (now.date() - dt.timedelta(days=window)).isoformat()
    known_uids = {events_mod.uid_of(raw, i) for i, raw in enumerate(items)}
    rows = conn.execute(
        select(EventOccurrence.id, EventOccurrence.event_uid, EventOccurrence.day, EventOccurrence.status).where(
            EventOccurrence.mosque_id == mid,
            (EventOccurrence.day >= since) | EventOccurrence.event_uid.not_in(known_uids),
        )
    ).all()
    existing = {(uid, day) for _i, uid, day, _s in rows}
    due = {(o.uid, o.day.isoformat()) for o in occs}
    stamp_now = db.now_iso()

    to_mark = [o for o in occs if (o.uid, o.day) not in covered and (o.uid, o.day.isoformat()) not in existing]
    clear_ids, orphan_ids = [], []
    for row_id, uid, day, status in rows:
        if status != MISSING:
            continue
        if uid not in known_uids:
            orphan_ids.append(row_id)
        elif (uid, dt.date.fromisoformat(day)) in covered:
            clear_ids.append(row_id)
        elif (uid, day) not in due and (uid, day) not in undetermined and uid not in unstamped:
            orphan_ids.append(row_id)  # the entry no longer produces that occurrence

    result["checked"] = len(occs)
    if dry_run:
        result.update(
            marked=len(to_mark),
            cleared=len(clear_ids),
            removed=len(orphan_ids),
            released=_release_lost(conn, mosque, True, days),
        )
        return
    wrote = 0
    for o in to_mark:
        result["marked"] += _insert_ignore(
            conn,
            mosque_id=mid,
            event_uid=o.uid,
            day=o.day.isoformat(),
            status=MISSING,
            run_id="",
            created_at=stamp_now,
            updated_at=stamp_now,
        )
    result["cleared"] = _delete_missing(conn, clear_ids)
    result["removed"] = _delete_missing(conn, orphan_ids)
    result["released"] = _release_lost(conn, mosque, False, days)
    wrote = result["marked"] + result["cleared"] + result["removed"] + result["released"]
    if wrote:
        orm.done(conn)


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
                "session": ev.session_on(d),
            }
        )
    return out


def _row(conn, mosque_id: int, uid: str, day: str):
    return conn.scalar(
        select(EventOccurrence).where(
            EventOccurrence.mosque_id == mosque_id, EventOccurrence.event_uid == uid, EventOccurrence.day == day
        )
    )


def exists(conn, mosque_id: int, uid: str, day: str) -> bool:
    return _row(conn, mosque_id, uid, day) is not None


def transition(conn, mosque_id: int, uid: str, day: str, frm: str, to: str) -> bool:
    """`frm` -> `to` in one `UPDATE ... WHERE status = frm`; False when no row moved (absent, or not in `frm`)."""
    res = conn.execute(
        update(EventOccurrence)
        .where(
            EventOccurrence.mosque_id == mosque_id,
            EventOccurrence.event_uid == uid,
            EventOccurrence.day == day,
            EventOccurrence.status == frm,
        )
        .values(status=to, updated_at=db.now_iso())
    )
    orm.done(conn)
    return res.rowcount == 1


def skip_many(conn, mosque_id: int, uid: str, until: str = "") -> int:
    """« Not held » for every missing occurrence of an entry (up to `until`, inclusive): a long series that was
    entered after the fact does not have to be cleared one session at a time. Returns how many moved."""
    where = [
        EventOccurrence.mosque_id == mosque_id,
        EventOccurrence.event_uid == uid,
        EventOccurrence.status == MISSING,
    ]
    if until:
        where.append(EventOccurrence.day <= until)
    res = conn.execute(update(EventOccurrence).where(*where).values(status=SKIPPED, updated_at=db.now_iso()))
    orm.done(conn)
    return res.rowcount or 0


class ReplayRefused(ValueError):
    """The requested attachment cannot be made (several sessions, unknown key, session not waiting)."""


def _split(key: str) -> tuple[str, str]:
    uid, _sep, day = key.partition("@")
    return uid, day


def check_attachable(conn, mosque_id: int, value: str) -> str:
    """`uid@YYYY-MM-DD` of the one session a video is the replay of; '' when none is asked. A list, a malformed
    key, or a session that is not waiting (already imported, marked not held, unknown) is refused."""
    value = (value or "").strip()
    if not value:
        return ""
    if "," in value:
        raise ReplayRefused(_("A video can be attached to one session at most."))
    uid, day = _split(value)
    row = _row(conn, mosque_id, uid, day) if "@" in value else None
    if row is None or row.status != MISSING:
        raise ReplayRefused(_("This session is not waiting for its replay."))
    return value


def metadata(conn, mosque_id: int, key: str) -> dict:
    """What the import form would have asked for, taken from the planning: type, title, speaker, series, session
    number and the day of the occurrence. A session attached to a video is described by the schedule, never by the client."""
    uid, day = _split(key)
    ev = _event_index(conn, mosque_id).get(uid)
    if ev is None:
        raise ReplayRefused(_("This session is not waiting for its replay."))
    return {
        "kind": ev.kind,
        "title": ev.title,
        "speaker": ev.speaker,
        "series": ev.series,
        "session_no": "" if ev.session is None else str(ev.session_on(dt.date.fromisoformat(day))),
        "date": day,
    }


def reserve(conn, mosque_id: int, key: str) -> bool:
    """Takes the session for the video about to be received: `missing` -> `imported` with an empty run, in one
    conditional UPDATE. False when someone else got it first: only one of two simultaneous imports wins."""
    uid, day = _split(key)
    return transition(conn, mosque_id, uid, day, MISSING, IMPORTED)


def confirm(conn, mosque_id: int, key: str, run_id: str) -> bool:
    """The video was received: its run is recorded on the reservation."""
    uid, day = _split(key)
    res = conn.execute(
        update(EventOccurrence)
        .where(
            EventOccurrence.mosque_id == mosque_id,
            EventOccurrence.event_uid == uid,
            EventOccurrence.day == day,
            EventOccurrence.status == IMPORTED,
            EventOccurrence.run_id == "",
        )
        .values(run_id=run_id, updated_at=db.now_iso())
    )
    orm.done(conn)
    return res.rowcount == 1


def release(conn, mosque_id: int, key: str) -> None:
    """The upload failed or was refused: the reservation is given back (only an empty one: a confirmed run stays)."""
    uid, day = _split(key)
    conn.execute(
        update(EventOccurrence)
        .where(
            EventOccurrence.mosque_id == mosque_id,
            EventOccurrence.event_uid == uid,
            EventOccurrence.day == day,
            EventOccurrence.status == IMPORTED,
            EventOccurrence.run_id == "",
        )
        .values(status=MISSING, updated_at=db.now_iso())
    )
    orm.done(conn)


def forget_event(conn, mosque_id: int, uid: str, only_missing: bool = False) -> None:
    """Drops the rows of an entry that was deleted (all) or whose days changed (only the ones still waiting)."""
    where = [EventOccurrence.mosque_id == mosque_id, EventOccurrence.event_uid == uid]
    if only_missing:
        where.append(EventOccurrence.status == MISSING)
    conn.execute(delete(EventOccurrence).where(*where))
    orm.done(conn)


def count_missing(conn, mosque_id: int) -> int:
    return (
        conn.scalar(
            select(func.count())
            .select_from(EventOccurrence)
            .where(EventOccurrence.mosque_id == mosque_id, EventOccurrence.status == MISSING)
        )
        or 0
    )
