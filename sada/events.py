"""Event programme: Friday khutba, dars, conference.

The programme lives in a JSON file editable by hand (`data/events.json`):

{
  "events": [
    {"kind": "dars", "title": "Tafsir de la sourate Al-Kahf", "speaker": "Imam Abdallah",
     "series": "Tafsir Al-Kahf", "session": 7,
     "recurrence": {"weekday": "mardi", "after": "isha", "offset_min": 15}, "max_min": 90},
    {"kind": "conference", "title": "Les droits des voisins", "speaker": "Cheikh X",
     "date": "2026-11-21", "time": "18:30", "publish": false}
  ]
}

An event has either a `date` + `time` (one-off), or a weekly `recurrence`:
`weekday` (in French), and the time — absolute (`time`) or relative to a prayer (`after` = dhuhr, asr,
maghrib, isha + `offset_min`), recomputed each day with the day's prayer times (whatever their source).

Tarawih (Ramadan night prayers) is the one kind that is daily: it carries a `period`
(`{"from": "2027-02-08", "until": "2027-03-09"}`) and nothing happens outside it. Its session time
is the END of isha (`isha_end`: the isha iqama of the mosque's timetable, else the adhan plus a usual delay,
plus the estimated length of isha), so isha itself is never broadcast; `offset_min` is the delay
from there to the tarawih proper. It is not kept in the programme: the back office builds it from
the mosque's Tarawih settings.

No I/O here apart from the programme file itself (tolerant read, atomic write): all the
computation is testable.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from .i18n import _
from .text import JOURS

KINDS = {"khutba", "dars", "conference", "tarawih"}
PRAYERS = ("dhuhr", "asr", "maghrib", "isha")
#: A tarawih at a fixed hour before this one is the end of the night that began the evening before (see Event.night_of).
AFTER_MIDNIGHT_BEFORE = dt.time(12, 0)
KIND_LABELS = {"khutba": "Khutba", "dars": "Dars", "conference": "Conférence", "tarawih": "Tarawih"}
#: How a tarawih is broadcast: `audio` = sound with a fixed full screen (the default), `video` =
#: camera and sound (chosen deliberately), `off` = not broadcast (never sent to the engine).
TARAWIH_MODES = ("off", "audio", "video")
#: Nominal start of a prayer, to tell whether a slot relative to it has passed when only the day is known.
NOMINAL_PRAYER_TIME = {
    "dhuhr": dt.time(13, 0),
    "asr": dt.time(16, 0),
    "maghrib": dt.time(19, 0),
    "isha": dt.time(21, 0),
}
#: Isha iqama unknown (the timetable has none): the prayer is assumed to start this long after the adhan.
ISHA_IQAMA_DELAY_MIN = 10.0
#: Default estimated length of the isha prayer itself, from its iqama.
ISHA_DEFAULT_MIN = 10.0
#: Header of a Friday khutba, used wherever a clip or a publication needs one: the type of the
#: record gives the header, the subject of the clip stays the subtitle. One constant only.
KHUTBA_TITLE = "Khutba du vendredi"


#: Highest session number accepted (the column of an imported session is a 32-bit integer).
MAX_SESSION = 100_000


def whole_session(value) -> int | None:
    """A stored session number (an integer, or the text of one in an old programme) as a whole number in
    1..MAX_SESSION, or None when it is not one."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 1 <= number <= MAX_SESSION else None


def kind_label(kind: str) -> str:
    return KIND_LABELS.get(kind, kind)


def header_title(kind: str, subject: str = "") -> str:
    """Header line of a clip or a publication: the record type, followed by its subject if any."""
    kind = (kind or "khutba").strip()
    if kind == "khutba":
        return KHUTBA_TITLE
    label = kind_label(kind)
    subject = (subject or "").strip()
    return f"{label} : {subject}" if subject else label


def parse_hhmm(value: str) -> dt.time:
    h, m = str(value).strip().split(":")[:2]
    h, m = int(h), int(m)
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError(_("invalid time: {value}", value=repr(value)))
    return dt.time(h, m)


def _as_datetime(day: dt.date, value) -> dt.datetime:
    """« 20:30 », time or datetime -> datetime of the requested day (datetime: time preserved)."""
    if isinstance(value, dt.datetime):
        return dt.datetime.combine(day, value.time())
    if isinstance(value, dt.time):
        return dt.datetime.combine(day, value)
    return dt.datetime.combine(day, parse_hhmm(value))


@dataclass
class EventInstance:
    starts: dt.datetime
    kind: str = "dars"
    title: str = ""
    speaker: str = ""
    series: str = ""
    session: int | None = None
    max_min: float | None = None
    publish: bool = True
    uid: str = ""
    mode: str = ""  # tarawih only: audio | video
    tarawih: dict | None = None  # tarawih only: after_isha, offset_min, silence_end_min, night, reciters

    def as_event(self) -> dict:
        """Canonical form of an event: the keys read by the machine and the scenes (those of SessionRec)."""
        out = {
            "kind": self.kind,
            "title": self.title,
            "speaker": self.speaker,
            "series": self.series,
            "session_no": self.session,
        }
        if self.kind == "tarawih":
            out.update(mode=self.mode, max_min=self.max_min, **(self.tarawih or {}))
        return out

    @property
    def label(self) -> str:
        return f"{kind_label(self.kind)} : {self.title}" if self.title else kind_label(self.kind)


@dataclass
class Recurrence:
    weekday: int | None  # None: every day (tarawih, bounded by its period)
    time: str | None = None
    after: str | None = None
    offset_min: float = 0.0


@dataclass
class Event:
    raw: dict = field(default_factory=dict)
    kind: str = "dars"
    title: str = ""
    speaker: str = ""
    series: str = ""
    session: int | None = None
    max_min: float | None = None
    publish: bool = True
    date: dt.date | None = None
    time: dt.time | None = None
    recurrence: Recurrence | None = None
    uid: str = ""
    mode: str = ""
    period: tuple[dt.date, dt.date] | None = None  # first and last day (tarawih)
    isha_min: float = ISHA_DEFAULT_MIN  # tarawih: estimated length of isha
    fixed: dt.time | None = None  # tarawih at a fixed hour (qiyam, tahajjud) instead of after the end of isha
    skipped: frozenset[dt.date] = frozenset()  # days marked « not held »: they do not use up a session number

    @cached_property
    def _slot_time(self) -> dt.time | None:
        """Start of the weekly slot as a time of day: the fixed time, else a nominal hour for a time relative to a
        prayer (the real one depends on the day's timetable, unknown here). None when it cannot be told."""
        rec = self.recurrence
        if rec is None:
            return None
        if rec.time:
            try:
                return parse_hhmm(rec.time)
            except ValueError:
                return None
        nominal = NOMINAL_PRAYER_TIME.get(rec.after or "")
        if nominal is None:
            return None
        shifted = dt.datetime.combine(dt.date(2000, 1, 1), nominal) + dt.timedelta(minutes=float(rec.offset_min or 0))
        return shifted.time() if shifted.date() == dt.date(2000, 1, 1) else None

    def first_slot_after(self, moment: dt.datetime) -> dt.date | None:
        """The first weekly slot that starts after `moment` (the slot of the day itself is gone once its time has
        passed). None for an entry that is not weekly."""
        if self.date is not None or self.recurrence is None or self.recurrence.weekday is None:
            return None
        first = moment.date()
        slot = self._slot_time
        if slot is not None and slot < moment.time():
            first += dt.timedelta(days=1)
        return first + dt.timedelta(days=(self.recurrence.weekday - first.weekday()) % 7)

    @cached_property
    def session_origin(self) -> dt.date | None:
        """The occurrence that carries `session` itself: the one of `session_from` when the entry has it, else the
        first one that starts after the entry was created (the slot of the day it was entered is already gone)."""
        if self.date is not None or self.recurrence is None or self.recurrence.weekday is None:
            return None
        raw = self.raw
        try:
            first = dt.date.fromisoformat(str(raw.get("session_from") or ""))
        except ValueError:
            try:
                created = dt.datetime.fromisoformat(str(raw.get("created") or "").strip()).replace(tzinfo=None)
            except ValueError:
                return None
            return self.first_slot_after(created)
        return first + dt.timedelta(days=(self.recurrence.weekday - first.weekday()) % 7)

    def session_on(self, day: dt.date) -> int | None:
        """Session number of the occurrence of `day`: `session` is the one of the first occurrence, each following
        occurrence counts one more and each previous one one less (an entry whose number was changed keeps its pending
        past occurrences in step). A day marked « not held » takes no number (the next one reuses it). None before
        the session 1."""
        if self.session is None:
            return None
        origin = self.session_origin
        if origin is None or day == origin:
            return self.session
        if day > origin:
            held = (day - origin).days // 7 - sum(1 for d in self.skipped if origin <= d < day and self.occurs_on(d))
            return self.session + held
        held = (origin - day).days // 7 - sum(1 for d in self.skipped if day <= d < origin and self.occurs_on(d))
        number = self.session - held
        return number if number >= 1 else None

    def night_of(self, day: dt.date) -> dt.date:
        """The night a tarawih on calendar day `day` belongs to. A prayer at a fixed hour before noon (qiyam, tahajjud:
        01:30, 03:00) is the end of the night that began the evening before: it belongs to the previous day."""
        if self.kind == "tarawih" and self.fixed is not None and self.fixed < AFTER_MIDNIGHT_BEFORE:
            return day - dt.timedelta(days=1)
        return day

    def occurs_on(self, day: dt.date) -> bool:
        if self.period is not None and not (self.period[0] <= self.night_of(day) <= self.period[1]):
            return False
        if self.date is not None:
            return self.date == day
        rec = self.recurrence
        return rec is not None and (rec.weekday is None or rec.weekday == day.weekday())

    def starts_on(self, day: dt.date, times: Mapping[str, object] | None = None) -> dt.datetime | None:
        """Start time on that day, or None if it cannot be computed (prayer missing)."""
        if not self.occurs_on(day):
            return None
        if self.date is not None and self.time is not None:
            return dt.datetime.combine(day, self.time)
        rec = self.recurrence
        if rec is None:
            return None
        if self.kind == "tarawih":
            if self.fixed is not None:
                return dt.datetime.combine(day, self.fixed)
            return isha_end(day, times, self.isha_min)
        if rec.time:
            return dt.datetime.combine(day, parse_hhmm(rec.time))
        if rec.after:
            base = (times or {}).get(rec.after)
            if base is None:
                return None
            return _as_datetime(day, base) + dt.timedelta(minutes=float(rec.offset_min or 0))
        return None

    def instance(self, day: dt.date, times: Mapping[str, object] | None = None) -> EventInstance | None:
        start = self.starts_on(day, times)
        if start is None:
            return None
        return EventInstance(
            starts=start,
            kind=self.kind,
            title=self.title,
            speaker=self.speaker,
            series=self.series,
            session=self.session_on(day),
            max_min=self.max_min,
            publish=self.publish,
            uid=self.uid,
            mode=self.mode,
            tarawih=self._night(day) if self.kind == "tarawih" else None,
        )

    def _night(self, day: dt.date) -> dict:
        """What a tarawih night carries to the engine: start rules, night number, reciters (the
        night's own list when the mosque set one, otherwise the roster, in order)."""
        raw = self.raw
        night = self.night_of(day)
        nights = raw.get("nights") if isinstance(raw.get("nights"), dict) else {}
        reciters = nights.get(night.isoformat()) or raw.get("reciters") or []
        origin = self.period[0] if self.period else None
        if raw.get("night_origin"):  # a qiyam counts its nights like the tarawih of the same Ramadan
            try:
                origin = dt.date.fromisoformat(str(raw["night_origin"]))
            except ValueError:
                pass
        return {
            # a prayer at a fixed hour starts on the voice as soon as it is the time: nothing precedes it
            "after_isha": bool(raw.get("after_isha")) or self.fixed is not None,
            "offset_min": float(self.recurrence.offset_min if self.recurrence else 0.0),
            "silence_end_min": float(raw["silence_end_min"]) if raw.get("silence_end_min") else None,
            "night": (night - origin).days + 1 if origin else None,
            "night_date": night.isoformat(),
            "reciters": [str(n).strip() for n in reciters if str(n).strip()],
        }


def uid_of(raw: Mapping, idx: int) -> str:
    """Stable identifier of a raw entry: its `uid`, or `kind-index`."""
    return str(raw.get("uid") or f"{str(raw.get('kind', 'dars')).strip().lower()}-{idx}")


def _parse(raw: dict, idx: int) -> Event:
    where = _("event #{index}", index=idx + 1) + (f" ({raw.get('title')!r})" if raw.get("title") else "")
    if not isinstance(raw, dict):
        raise ValueError(_("{where}: a JSON object is expected", where=where))
    kind = str(raw.get("kind", "dars")).strip().lower()
    if kind not in KINDS:
        raise ValueError(
            _("{where}: unknown type {kind} (expected: {valid})", where=where, kind=repr(kind), valid=sorted(KINDS))
        )
    if kind == "tarawih":
        return _parse_tarawih(raw, idx, where)
    title = str(raw.get("title", "")).strip()
    if not title:
        raise ValueError(_("{where}: title missing", where=where))
    rec = None
    if raw.get("recurrence"):
        r = raw["recurrence"]
        if not isinstance(r, dict):
            raise ValueError(_("{where}: “recurrence” must be an object", where=where))
        wd = str(r.get("weekday", "")).strip().lower()
        if wd not in JOURS:
            raise ValueError(
                _(
                    "{where}: unknown recurrence weekday {weekday} (expected: {valid})",
                    where=where,
                    weekday=repr(wd),
                    valid=JOURS,
                )
            )
        after = str(r.get("after", "")).strip().lower() or None
        if after and after not in PRAYERS:
            raise ValueError(
                _(
                    "{where}: unknown prayer {prayer} (expected: {valid})",
                    where=where,
                    prayer=repr(after),
                    valid=PRAYERS,
                )
            )
        if not after and not r.get("time"):
            raise ValueError(_("{where}: a recurrence needs “time” or “after”", where=where))
        rec = Recurrence(
            weekday=JOURS.index(wd), time=r.get("time"), after=after, offset_min=float(r.get("offset_min", 0) or 0)
        )
    date = time = None
    if raw.get("date"):
        try:
            date = dt.date.fromisoformat(str(raw["date"]))
        except ValueError as e:
            raise ValueError(_("{where}: invalid date {date}", where=where, date=repr(raw["date"]))) from e
        if not raw.get("time"):
            raise ValueError(_("{where}: a date also needs a time", where=where))
        time = parse_hhmm(raw["time"])
    if date is None and rec is None:
        raise ValueError(_("{where}: neither “date” nor “recurrence”", where=where))
    session = raw.get("session")
    skipped = set()
    for d in raw.get("skipped") or []:
        try:
            skipped.add(dt.date.fromisoformat(str(d)))
        except ValueError:
            continue
    return Event(
        raw=raw,
        kind=kind,
        title=title,
        speaker=str(raw.get("speaker", "") or "").strip(),
        series=str(raw.get("series", "") or "").strip(),
        session=int(session) if session not in (None, "") else None,
        max_min=float(raw["max_min"]) if raw.get("max_min") else None,
        publish=bool(raw.get("publish", True)),
        date=date,
        time=time,
        recurrence=rec,
        uid=uid_of(raw, idx),
        skipped=frozenset(skipped),
    )


def _parse_tarawih(raw: dict, idx: int, where: str) -> Event:
    """Nightly tarawih: a period, a start after isha, a broadcast mode. Anything else is refused,
    so a malformed entry can never be planned all year long or on top of isha."""
    mode = str(raw.get("mode", "audio")).strip().lower()
    if mode not in ("audio", "video"):
        raise ValueError(_("{where}: invalid tarawih mode {mode}", where=where, mode=repr(mode)))
    period = raw.get("period")
    try:
        first = dt.date.fromisoformat(str(period["from"]))
        last = dt.date.fromisoformat(str(period["until"]))
    except (KeyError, TypeError, ValueError) as e:
        raise ValueError(_("{where}: a tarawih needs a period (from, until)", where=where)) from e
    if last < first:
        raise ValueError(_("{where}: the period ends before it starts", where=where))
    r = raw.get("recurrence") or {}
    offset = float(r.get("offset_min", 0) or 0) if isinstance(r, dict) else 0.0
    isha_min = float(raw.get("isha_min") or ISHA_DEFAULT_MIN)
    fixed = None
    if raw.get("time"):  # qiyam / tahajjud: a fixed hour on each night of the period, instead of the end of isha
        try:
            fixed = parse_hhmm(str(raw["time"]))
        except ValueError as e:
            raise ValueError(_("{where}: invalid time {time}", where=where, time=repr(raw["time"]))) from e
        offset = 0.0
    if offset < 0 or isha_min < 5:
        raise ValueError(_("{where}: a tarawih starts after isha (positive offset)", where=where))
    return Event(
        raw=raw,
        kind="tarawih",
        title=str(raw.get("title", "") or "").strip() or KIND_LABELS["tarawih"],
        speaker=str(raw.get("speaker", "") or "").strip(),
        max_min=float(raw["max_min"]) if raw.get("max_min") else None,
        publish=bool(raw.get("publish", True)),
        recurrence=Recurrence(
            weekday=None,
            time=fixed.strftime("%H:%M") if fixed else None,
            after=None if fixed else "isha",
            offset_min=offset,
        ),
        uid=uid_of(raw, idx),
        mode=mode,
        period=(first, last),
        isha_min=isha_min,
        fixed=fixed,
    )


def isha_end(day: dt.date, times: Mapping[str, object] | None, isha_min: float = ISHA_DEFAULT_MIN):
    """Estimated end of isha on that day: its iqama (`isha_iqama`) when published, else
    the adhan plus the usual delay, plus the length of the prayer. None without an isha time."""
    times = times or {}
    if times.get("isha_iqama"):
        start = _as_datetime(day, times["isha_iqama"])
    elif times.get("isha"):
        start = _as_datetime(day, times["isha"]) + dt.timedelta(minutes=ISHA_IQAMA_DELAY_MIN)
    else:
        return None
    return start + dt.timedelta(minutes=isha_min)


def loads(text: str) -> list[Event]:
    data = json.loads(text or "{}")
    items = data.get("events", []) if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError(_("“events” must be a list"))
    return [_parse(raw, i) for i, raw in enumerate(items)]


def load(path: str | Path) -> tuple[list[Event], str | None]:
    """(events, readable error). A missing file is not an error: the programme is empty."""
    p = Path(path)
    if not p.exists():
        return [], None
    try:
        return loads(p.read_text(encoding="utf-8")), None
    except (ValueError, json.JSONDecodeError) as e:
        return [], _("programme unreadable ({path}): {error}", path=p, error=e)


def from_backoffice(backoffice_url: str, api_port: int, fetch=None, log=None) -> list[Event] | None:
    """The mosque's programme, kept by the back office; None when it cannot be reached
    (the caller then falls back on the local file, the live never waits on the back office)."""
    log = log or (lambda _m: None)
    if not backoffice_url:
        return None
    import urllib.request
    from urllib.parse import urlencode

    from .backoffice.internal import HEADER, token

    def _get(url: str, tok: str) -> dict:  # pragma: no cover (network)
        req = urllib.request.Request(url, headers={HEADER: tok})
        with urllib.request.urlopen(req, timeout=3) as r:  # noqa: S310 — configured back office
            return json.loads(r.read(1 << 20))

    url = backoffice_url.rstrip("/") + "/api/v1/internal/events?" + urlencode({"port": api_port or 0})
    try:
        items = ((fetch or _get)(url, token()) or {}).get("events")
    except Exception as e:  # noqa: BLE001
        log(_("Programme: back office unreachable ({error}), local file used", error=e))
        return None
    if not isinstance(items, list):
        return None
    out = []
    for i, raw in enumerate(items):
        try:
            out.append(_parse(raw, i))
        except ValueError as e:
            log(_("Programme: entry skipped ({error})", error=e))
    return out


def parse(raw: dict, idx: int = 0) -> Event:
    """One entry, validated with the same rules as the ones read from the file."""
    return _parse(raw, idx)


def read_raw(path: str | Path) -> list[dict]:
    """Raw entries of the programme, validated and carrying a uid; unknown keys are kept.

    A missing file is an empty programme. An unreadable one raises ValueError: callers must
    never replace a file they could not read.
    """
    p = Path(path)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8") or "{}")
        items = data.get("events", []) if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise ValueError(_("“events” must be a list"))
        for i, raw in enumerate(items):
            _parse(raw, i)
    except (ValueError, OSError) as e:
        raise ValueError(str(e)) from e
    for i, raw in enumerate(items):
        raw.setdefault("uid", uid_of(raw, i))  # same value as the one deduced from the position
    return items


def write_raw(path: str | Path, items: Iterable[dict]) -> None:
    """Atomically replace the programme: a reader never sees a half-written file."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps({"events": list(items)}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def instances_on(
    events: Iterable[Event], day: dt.date, times: Mapping[str, object] | None = None
) -> list[EventInstance]:
    out = []
    for ev in events:
        if not ev.publish:
            continue
        inst = ev.instance(day, times)
        if inst is not None:
            out.append(inst)
    return sorted(out, key=lambda i: i.starts)


def next_instances(
    events: Iterable[Event],
    after: dt.datetime,
    count: int = 2,
    days: int = 21,
    times_for: Callable[[dt.date], Mapping[str, object] | None] | None = None,
) -> list[EventInstance]:
    """Next events after `after` (prayer times supplied by `times_for`)."""
    events = [e for e in events if e.publish]
    found: list[EventInstance] = []
    for k in range(days + 1):
        day = after.date() + dt.timedelta(days=k)
        times = times_for(day) if times_for else None
        for inst in instances_on(events, day, times):
            if inst.starts > after:
                found.append(inst)
        if len(found) >= count:
            break
    return found[:count]
