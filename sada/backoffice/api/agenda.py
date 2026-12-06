"""Schedule of dars and conferences, stored per mosque (`events_store`), validated by `sada.events`."""

from __future__ import annotations

import datetime as dt
import re
import secrets
import threading

from fastapi import APIRouter

from ... import events as events_mod
from ...i18n import _
from ...text import JOURS
from .. import db, events_store, replays
from ..context import Conflict, Ctx, CtxDep, Invalid, NotFound
from .common import _ok

router = APIRouter()


# ------------------------------------------------------------------ programme: dars and conferences

AGENDA_KINDS = ("dars", "conference")  # the Friday khutba is not an event to enter
_agenda_lock = threading.Lock()


def _agenda_read(ctx: Ctx) -> list[dict]:
    """The mosque's events. The former programme file, if any, is taken over first."""
    try:
        events_store.adopt(ctx.conn, ctx.mosque["id"], ctx.request.app.state.events_file)
    except ValueError as e:
        raise Invalid(_("The schedule file cannot be read, fix it first: {error}", error=e)) from e
    return events_store.read(ctx.conn, ctx.mosque["id"])


def _agenda_clean(f: dict, uid: str) -> dict:
    """Form (flat fields, as text) -> canonical event, validated by the engine itself."""
    s = lambda k: (f.get(k) or "").strip()  # noqa: E731
    kind = s("kind").lower() or "dars"
    if kind not in AGENDA_KINDS:
        raise Invalid(_("Unknown type: choose a dars or a conference."))
    raw: dict = {
        "uid": uid,
        "kind": kind,
        "title": s("title")[:200],
        "speaker": s("speaker")[:120],
        "series": s("series")[:200],
        "publish": s("publish").lower() not in ("0", "false", "non", "off"),
    }
    if s("session"):
        try:
            raw["session"] = int(s("session"))
        except ValueError as e:
            raise Invalid(_("The session number must be a whole number.")) from e
        if raw["session"] < 1:
            raise Invalid(_("The session number must be positive."))
        if raw["session"] > events_mod.MAX_SESSION:
            raise Invalid(_("The session number must be at most {max}.", max=events_mod.MAX_SESSION))
    if s("max_min"):
        try:
            raw["max_min"] = float(s("max_min").replace(",", "."))
        except ValueError as e:
            raise Invalid(_("The maximum duration must be a number of minutes.")) from e
        if raw["max_min"] <= 0:
            raise Invalid(_("The maximum duration must be positive."))
    if s("mode") == "weekly":
        rec: dict = {"weekday": s("weekday").lower()}
        if s("after"):
            rec["after"] = s("after").lower()
            try:
                rec["offset_min"] = float(s("offset_min").replace(",", ".") or 0)
            except ValueError as e:
                raise Invalid(_("The offset must be a number of minutes.")) from e
        else:
            rec["time"] = s("time")
        raw["recurrence"] = rec
    else:
        raw["date"], raw["time"] = s("date"), s("time")
    try:
        events_mod.parse(raw)
    except ValueError as e:
        # `sada.events` prefixes its message with the event number: keep the reason, readable.
        msg = re.sub(r"^(?:événement|event) #\d+( \([^)]*\))? ?: ?", "", str(e), flags=re.IGNORECASE).strip()
        msg = msg[:1].upper() + msg[1:]
        raise Invalid(msg if msg.endswith(".") else msg + ".") from e
    return raw


def _keep_session_origin(raw: dict, old: dict, days_changed: bool, now: dt.datetime) -> None:
    """The number of a recurring entry belongs to its first occurrence. Edited without touching it, the entry keeps
    its origin (`session_from`, or the creation stamp). Given a new number, it is the one of the next occurrence:
    the origin moves there. Changed days restart the count with the new `created` stamp."""
    if days_changed or raw.get("session") is None:
        return
    if raw.get("session") == events_mod.whole_session(old.get("session")):
        if old.get("session_from"):
            raw["session_from"] = old["session_from"]
        return
    slot = events_mod.parse(raw).first_slot_after(now)  # a slot of today already gone does not count
    if slot is not None:
        raw["session_from"] = slot.isoformat()


def _agenda_item(raw: dict, idx: int, today: dt.date) -> dict:
    """A row of the list: the event and its next occurrence (date only: the time relative to
    a prayer depends on the day's timetable)."""
    ev = events_mod.parse(raw)
    rec = raw.get("recurrence") or None
    nxt = None
    if ev.date is not None:
        nxt = ev.date
    elif ev.recurrence is not None:
        nxt = today + dt.timedelta(days=(ev.recurrence.weekday - today.weekday()) % 7)
    return {
        "id": events_mod.uid_of(raw, idx),
        "kind": ev.kind,
        "kind_label": events_mod.kind_label(ev.kind),
        "title": ev.title,
        "speaker": ev.speaker,
        "series": ev.series,
        "session": ev.session,  # the number of the first occurrence: what the form edits
        "next_session": ev.session_on(nxt) if nxt else ev.session,  # the one the next occurrence carries
        "max_min": ev.max_min,
        "publish": ev.publish,
        "mode": "weekly" if rec else "once",
        "date": raw.get("date") or "",
        "time": raw.get("time") or (rec or {}).get("time") or "",
        "weekday": (rec or {}).get("weekday") or "",
        "after": (rec or {}).get("after") or "",
        "offset_min": (rec or {}).get("offset_min") or 0,
        "next": nxt.isoformat() if nxt else "",
        "past": bool(ev.date and ev.date < today),
    }


def _agenda_now(ctx: Ctx) -> dt.datetime:
    """Current time of the mosque (naive)."""
    try:
        return dt.datetime.now(db.timezone(ctx.mosque)).replace(tzinfo=None)
    except Exception:  # noqa: BLE001 — unknown timezone: machine time
        return dt.datetime.now()


def _agenda_today(ctx: Ctx) -> dt.date:
    return _agenda_now(ctx).date()


def _agenda_list(ctx: Ctx) -> dict:
    items = _agenda_read(ctx)
    today = _agenda_today(ctx)
    rows = [
        _agenda_item(r, i, today) for i, r in enumerate(items) if str(r.get("kind", "dars")).lower() in AGENDA_KINDS
    ]
    rows.sort(key=lambda r: (r["past"], r["next"] or "9999", r["time"] or "99:99", r["title"].lower()))
    return {
        "items": rows,
        "total": len(rows),
        "kinds": {k: events_mod.kind_label(k) for k in AGENDA_KINDS},
        "weekdays": list(JOURS),
        "prayers": list(events_mod.PRAYERS),
        "today": today.isoformat(),
        "replays_missing": replays.count_missing(ctx.conn, ctx.mosque["id"]),
    }


@router.get("/events")
def events_list(ctx: CtxDep):
    """Schedule of dars and conferences, next occurrences first, past events at the end."""
    return _agenda_list(ctx)


@router.post("/events")
async def event_create(ctx: CtxDep):
    f = await ctx.body()
    ctx.require("assign")
    with _agenda_lock:
        items = _agenda_read(ctx)
        raw = _agenda_clean(f, secrets.token_hex(4))
        raw["created"] = replays.stamp(ctx.mosque)  # only the sessions that start after it can be missing
        events_store.write(ctx.conn, ctx.mosque["id"], [*items, raw])
    db.audit(
        ctx.conn,
        ctx.mosque["id"],
        ctx.user["id"],
        "programme.cree",
        "programme",
        None,
        ip=ctx.ip,
        uid=raw["uid"],
        type=raw["kind"],
        titre=raw["title"],
    )
    return _ok(_("“{title}” added to the schedule.", title=raw["title"]), id=raw["uid"])


@router.put("/events/{uid}")
async def event_update(uid: str, ctx: CtxDep):
    f = await ctx.body()
    ctx.require("assign")
    with _agenda_lock:
        items = _agenda_read(ctx)
        pos = next((i for i, r in enumerate(items) if events_mod.uid_of(r, i) == uid), None)
        if pos is None:
            raise NotFound()
        raw = _agenda_clean(f, uid)
        old = items[pos]
        # Changing the days restarts the clock: the sessions of the former days can no longer be missing.
        days_changed = any(old.get(k) != raw.get(k) for k in ("recurrence", "date", "time"))
        raw["created"] = old["created"] if old.get("created") and not days_changed else replays.stamp(ctx.mosque)
        _keep_session_origin(raw, old, days_changed, _agenda_now(ctx))
        items[pos] = raw  # the identifier (uid) is written: it no longer depends on the position
        events_store.write(ctx.conn, ctx.mosque["id"], items)
        if days_changed:
            replays.forget_event(ctx.conn, ctx.mosque["id"], uid, only_missing=True)
    db.audit(
        ctx.conn,
        ctx.mosque["id"],
        ctx.user["id"],
        "programme.modifie",
        "programme",
        None,
        ip=ctx.ip,
        uid=uid,
        type=raw["kind"],
        titre=raw["title"],
    )
    return _ok(_("“{title}” updated.", title=raw["title"]), id=uid)


@router.delete("/events/{uid}")
async def event_delete(uid: str, ctx: CtxDep):
    await ctx.body()  # checks the anti-replay token
    ctx.require("assign")
    with _agenda_lock:
        items = _agenda_read(ctx)
        pos = next((i for i, r in enumerate(items) if events_mod.uid_of(r, i) == uid), None)
        if pos is None:
            raise NotFound()
        gone = items.pop(pos)
        events_store.write(ctx.conn, ctx.mosque["id"], items)
        replays.forget_event(ctx.conn, ctx.mosque["id"], uid)
    db.audit(
        ctx.conn,
        ctx.mosque["id"],
        ctx.user["id"],
        "programme.supprime",
        "programme",
        None,
        ip=ctx.ip,
        uid=uid,
        type=gone.get("kind"),
        titre=gone.get("title"),
    )
    return _ok(_("“{title}” removed from the schedule.", title=gone.get("title")))


# ------------------------------------------------------------------ replays missing from the schedule


def _day(value: str) -> str:
    try:
        return dt.date.fromisoformat(value).isoformat()
    except ValueError as e:
        raise Invalid(_("Invalid date.")) from e


@router.get("/replays")
def replays_list(ctx: CtxDep, day: str = ""):
    """Planned sessions waiting for their replay (oldest first); `day` keeps those of one date."""
    items = replays.pending(ctx.conn, ctx.mosque, dt.date.fromisoformat(_day(day)) if day else None)
    return {"items": items, "total": len(items)}


@router.post("/replays/sweep")
async def replays_sweep(ctx: CtxDep):
    """Checks the schedule now instead of waiting for the periodic pass."""
    await ctx.body()
    ctx.require("assign")
    res = replays.sweep(ctx.conn, ctx.mosque, full=True)
    if res.get("error"):
        raise Invalid(_("The check could not run: the mosque's time zone is invalid."))
    return _ok(
        _("{count} session(s) waiting for their replay.", count=len(replays.pending(ctx.conn, ctx.mosque))), **res
    )


def _replay_change(ctx: Ctx, uid: str, day: str, frm: str, to: str, action: str) -> dict:
    day = _day(day)
    if not replays.transition(ctx.conn, ctx.mosque["id"], uid, day, frm, to):
        if replays.exists(ctx.conn, ctx.mosque["id"], uid, day):
            raise Conflict(_("This session is no longer in the state this action needs."))
        raise NotFound()
    db.audit(ctx.conn, ctx.mosque["id"], ctx.user["id"], action, "programme", None, ip=ctx.ip, uid=uid, day=day)
    return _ok("")


@router.post("/replays/{uid}/{day}/skip")
async def replay_skip(uid: str, day: str, ctx: CtxDep):
    """« Not held »: cancelled session (speaker absent...). It is no longer reported."""
    await ctx.body()
    ctx.require("assign")
    return _replay_change(ctx, uid, day, replays.MISSING, replays.SKIPPED, "schedule.not_held")


@router.post("/replays/{uid}/{day}/reopen")
async def replay_reopen(uid: str, day: str, ctx: CtxDep):
    """Undoes « not held »: the session waits for its replay again."""
    await ctx.body()
    ctx.require("assign")
    return _replay_change(ctx, uid, day, replays.SKIPPED, replays.MISSING, "schedule.replay_expected")


@router.post("/replays/{uid}/skip-all")
async def replay_skip_all(uid: str, ctx: CtxDep):
    """« Not held » for every session of an entry still waiting (an entry created after the fact)."""
    f = await ctx.body()
    ctx.require("assign")
    until = _day(f["until"]) if (f.get("until") or "").strip() else ""
    n = replays.skip_many(ctx.conn, ctx.mosque["id"], uid, until)
    if n:
        db.audit(
            ctx.conn,
            ctx.mosque["id"],
            ctx.user["id"],
            "schedule.not_held_many",
            "programme",
            None,
            ip=ctx.ip,
            uid=uid,
            count=n,
        )
    return _ok(_("{count} session(s) marked as not held.", count=n), count=n)
