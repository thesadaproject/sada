"""Sada Screen: read-only receivers that show the mosque's live on a TV inside the mosque.

A screen is paired once with a short code typed in the console, exactly like a Sada Studio (the pairing machine is
`studio_devices`, with `studio_devices.SCREEN` for tables and prefix), then runs unattended. Its credential is
`sscr_<id>.<secret>` (only the hash is stored). It opens the screen routes of its own mosque and nothing else: the
studio, publish, control room and back office routes only know `sdev_` credentials or a session, and the screen
routes only know `sscr_` (see docs/screen-receiver.md).

What a screen does with it: poll `/screen/state` (also its heartbeat), read the programme of its mosque over
WHEP (HLS as a fallback) through the back office, and fall back to the public prayer-time page outside a live.
"""

from __future__ import annotations

import datetime as dt
import hmac
import json
import re
import threading
import time

from sqlalchemy import select, update

from ..i18n import _
from . import captions_live, db, live, live_watch, orm, recitation_live, setup_session, studio_devices
from .context import DeviceRefused
from .models import Mosque, ScreenDevice

PREFIX = studio_devices.SCREEN.prefix
POLL_S = 5
ONLINE_S = 30  # seen within this delay: online in the console
WATCHING_S = 30  # a programme read within this delay: watching
IDLE_MODES = ("prayer_times", "black")
MAX_SESSIONS = 8  # WHEP sessions remembered per screen (it only ever holds one; retries leave a few behind)
_WATCH_WRITE_S = 5.0  # `watched_at` is written at most this often (HLS asks for a file every second or two)
_BEARER = re.compile(r"^Bearer\s+(sscr_(\d{1,9})\.([A-Za-z0-9_-]{20,100}))\s*$")


def _h(value: str) -> str:
    return studio_devices._h(value)


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return dt.datetime.fromtimestamp(ts, dt.UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


# ------------------------------------------------------------------ credential


def authenticate(
    conn, header: str | None, ip: str | None = None, user_agent: str | None = None, heartbeat: bool = False
) -> tuple[dict, dict]:
    """(screen, mosque) named by an `Authorization: Bearer sscr_…` header. Raises `DeviceRefused` otherwise.

    A studio credential (`sdev_`) is not a screen credential: refused as malformed. A revoked screen is refused on
    its very next call. `heartbeat` (the state poll) records when the screen was last seen, from where and with
    which browser."""
    m = _BEARER.match(header or "")
    if not m:
        raise DeviceRefused("invalid", _("screen credential missing or malformed"))
    scr = orm.first(conn, ScreenDevice, id=int(m.group(2)))
    if scr is None or not scr["secret_hash"] or not hmac.compare_digest(scr["secret_hash"], _h(m.group(3))):
        raise DeviceRefused("invalid", _("screen credential unknown"))
    if scr["revoked_at"]:
        raise DeviceRefused("revoked", _("this screen has been removed by the mosque"))
    mosque = orm.first(conn, Mosque, id=scr["mosque_id"])
    if mosque is None:
        raise DeviceRefused("invalid", _("screen credential unknown"))
    if heartbeat:
        values = {"last_seen_at": time.time(), "last_ip": ip, "user_agent": (user_agent or "")[:300] or None}
        conn.execute(update(ScreenDevice).where(ScreenDevice.id == scr["id"]).values(**values))
        orm.done(conn)
        scr.update(values)
    elif scr["last_seen_at"] is None:
        # Mark the screen as having spoken on its first authenticated call of any kind
        # so `studio_devices.poll` can no longer reissue/overwrite its secret.
        seen = time.time()
        conn.execute(
            update(ScreenDevice)
            .where(ScreenDevice.id == scr["id"], ScreenDevice.last_seen_at.is_(None))
            .values(last_seen_at=seen)
        )
        orm.done(conn)
        scr["last_seen_at"] = seen
    return scr, mosque


# ------------------------------------------------------------------ the programme: live or not


_HEALTH_TTL = 2.0  # several screens poll every few seconds: the relay is asked at most this often per path
_health_cache: dict[str, tuple[float, dict | None]] = {}
_live_since: dict[int, float] = {}
_RECITATION_SETTING_TTL = 5.0
_recitation_settings: dict[int, tuple[float, bool]] = {}
_captions_settings: dict[int, tuple[float, bool]] = {}
_lock = threading.Lock()


def _health(path: str) -> dict | None:
    now = time.monotonic()
    with _lock:
        hit = _health_cache.get(path)
        if hit and now - hit[0] < _HEALTH_TTL:
            return hit[1]
    h = live_watch.health(path)
    with _lock:
        _health_cache[path] = (now, h)
    return h


def programme(conn, mosque: dict) -> tuple[bool, float | None]:
    """(live, since): is the mosque's programme on the relay, and since when (epoch s, as seen by this server).

    Same notion as the control room's programme monitor: the orchestrator's monitoring copy is received. Two
    refinements for a screen in a prayer hall: a rehearsal (setup mode, which feeds the same path) is never
    shown, and when the relay's API does not answer the engine's own word (on the air or not) decides."""
    if setup_session.current(conn, mosque["id"]) is not None:
        on = False
    else:
        path = live_watch.path_of(conn, mosque, "program") or ""
        h = _health(path) if path else {"online": False}
        on = bool(h.get("online")) if h is not None else live.on_air(live.status_cached(mosque))
    with _lock:
        if on:
            since = _live_since.setdefault(mosque["id"], time.time())
        else:
            _live_since.pop(mosque["id"], None)
            since = None
    if not on:
        recitation_live.clear(mosque["id"])
        captions_live.clear(mosque["id"])
    return on, since


def _setting(conn, column, cache: dict[int, tuple[float, bool]], mosque_id: int, now: float | None) -> bool:
    now = time.monotonic() if now is None else now
    with _lock:
        cached = cache.get(mosque_id)
        if cached and now - cached[0] < _RECITATION_SETTING_TTL:
            return cached[1]
    enabled = bool(conn.execute(select(column).where(Mosque.id == mosque_id)).scalar())
    with _lock:
        cache[mosque_id] = (now, enabled)
    return enabled


def recitation_enabled(conn, mosque_id: int, now: float | None = None) -> bool:
    """The mosque setting, cached briefly for the one-second receiver poll."""
    return _setting(conn, Mosque.recitation_screens, _recitation_settings, mosque_id, now)


def captions_enabled(conn, mosque_id: int, now: float | None = None) -> bool:
    """Same, for the French captions of the khutba."""
    return _setting(conn, Mosque.captions_screens, _captions_settings, mosque_id, now)


def invalidate_captions_setting(mosque_id: int) -> None:
    with _lock:
        _captions_settings.pop(mosque_id, None)


def invalidate_recitation_setting(mosque_id: int) -> None:
    with _lock:
        _recitation_settings.pop(mosque_id, None)


def reset() -> None:
    """For tests: forget the caches."""
    with _lock:
        _health_cache.clear()
        _live_since.clear()
        _recitation_settings.clear()
        _captions_settings.clear()
    recitation_live.reset()
    captions_live.reset()


# ------------------------------------------------------------------ views


def state(scr: dict, mosque: dict, on: bool, since: float | None) -> dict:
    """What `/screen/state` answers to the screen itself."""
    return {
        "name": scr["name"],
        "mosque": {"name": mosque["name"], "slug": mosque["slug"]},
        "live": on,
        "since": _iso(since),
        "audio": bool(scr["audio"]),
        "idle": scr["idle"] if scr["idle"] in IDLE_MODES else "prayer_times",
        "poll_s": POLL_S,
        "rev": scr["rev"],
        "recitation_screens": bool(mosque.get("recitation_screens", 0)),
        "captions_screens": bool(mosque.get("captions_screens", 0)),
        # captions of the khutba on air follow the speech now: a text-only screen shows them, else the picture. Sure
        # texts alone come now and then, and would leave it empty.
        "captions_live": on
        and bool(mosque.get("captions_screens", 0))
        and bool(mosque.get("captions_automatic", 0))
        and captions_live.running(mosque["id"]),
    }


def is_online(scr: dict, now: float) -> bool:
    return not scr["revoked_at"] and scr["last_seen_at"] is not None and now - scr["last_seen_at"] < ONLINE_S


def is_watching(scr: dict, now: float, on: bool) -> bool:
    """A programme read in the last 30 s (WHEP offer, ICE, HLS file), or a WHEP session still open while the
    programme is on and the screen keeps polling (a WebRTC session sends nothing more through the back office)."""
    if not is_online(scr, now):
        return False
    if scr["watched_at"] is not None and now - scr["watched_at"] < WATCHING_S:
        return True
    return on and bool(sessions(scr))


def public(scr: dict, now: float, on: bool = False) -> dict:
    """A screen as the console shows it (never a secret)."""
    return {
        "id": scr["id"],
        "name": scr["name"],
        "online": is_online(scr, now),
        "last_seen": _iso(scr["last_seen_at"]),
        "user_agent": scr["user_agent"] or None,
        "audio": bool(scr["audio"]),
        "idle": scr["idle"] if scr["idle"] in IDLE_MODES else "prayer_times",
        "created_at": scr["created_at"],
        "watching": is_watching(scr, now, on),
    }


# ------------------------------------------------------------------ console changes


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def change(conn, scr: dict, body: dict) -> tuple[dict, dict]:
    """Applies `{name?, audio?, idle?}` from the console: (new values, previous values of what changed).

    Bumps `rev` when anything changed, so the screen picks it up at its next poll."""
    values: dict = {}
    if "name" in body:
        name = " ".join(str(body.get("name") or "").split())[:60]
        if not name:
            raise Refused(422, "name_required", _("Give the screen a name (for example “Women's room”)."))
        if studio_devices.device_name_taken(conn, scr["mosque_id"], name, except_id=scr["id"], model=ScreenDevice):
            raise Refused(409, "name_taken", _("A screen of this mosque already has this name."))
        values["name"] = name
    if "audio" in body:
        if not isinstance(body["audio"], bool):
            raise Refused(422, "bad_audio", _("The sound is on (true) or off (false)."))
        values["audio"] = int(body["audio"])
    if "idle" in body:
        if body["idle"] not in IDLE_MODES:
            raise Refused(422, "bad_idle", _("Outside a live the screen shows the prayer times or stays black."))
        values["idle"] = body["idle"]
    changed = {k: v for k, v in values.items() if scr[k] != v}
    if changed:
        conn.execute(
            update(ScreenDevice).where(ScreenDevice.id == scr["id"]).values(**changed, rev=ScreenDevice.rev + 1)
        )
        orm.done(conn)
    before = {k: scr[k] for k in changed}
    return changed, before


def revoke(conn, scr: dict, user_id: int | None) -> None:
    conn.execute(
        update(ScreenDevice)
        .where(ScreenDevice.id == scr["id"])
        .values(revoked_at=db.now_iso(), revoked_by=user_id, whep_sessions="[]")
    )
    orm.done(conn)


# ------------------------------------------------------------------ programme reads (WHEP sessions, HLS)


def _items(scr: dict) -> list[list]:
    try:
        raw = json.loads(scr.get("whep_sessions") or "[]")
    except ValueError:
        return []
    return [[s[0], s[1] if len(s) > 1 else 0] for s in raw if isinstance(s, list) and s and isinstance(s[0], str)]


def sessions(scr: dict) -> list[str]:
    return [s for s, _at in _items(scr)]


def _save_sessions(conn, scr: dict, items: list[list]) -> bool:
    text = json.dumps(items[-MAX_SESSIONS:])
    updated = conn.execute(
        update(ScreenDevice)
        .where(ScreenDevice.id == scr["id"], ScreenDevice.revoked_at.is_(None))
        .values(whep_sessions=text)
    ).rowcount
    orm.done(conn)
    if updated:
        scr["whep_sessions"] = text
    return updated == 1


def add_session(conn, scr: dict, session: str, now: float | None = None) -> bool:
    """Records an open WHEP session. Returns False if the screen was revoked meanwhile."""
    now = time.time() if now is None else now
    fresh = orm.first(conn, ScreenDevice, id=scr["id"])
    if fresh is None or fresh["revoked_at"]:
        return False
    items = [i for i in _items(fresh) if i[0] != session] + [[session, now]]
    if not _save_sessions(conn, scr, items):
        return False
    watched(conn, scr, now, force=True)
    return True


def drop_session(conn, scr: dict, session: str) -> None:
    fresh = orm.first(conn, ScreenDevice, id=scr["id"])
    if fresh is None or fresh["revoked_at"]:
        return
    items = _items(fresh)
    if any(i[0] == session for i in items):
        _save_sessions(conn, scr, [i for i in items if i[0] != session])


_FRESH_SESSION_S = 15.0


def forget_sessions(conn, scr: dict, now: float | None = None) -> None:
    """The programme is off: the relay closed every reader, nothing left to close. A session opened a few seconds
    ago is kept (the relay's state is read through a short cache: the live may have started meanwhile)."""
    now = time.time() if now is None else now
    fresh = orm.first(conn, ScreenDevice, id=scr["id"])
    if fresh is None or fresh["revoked_at"]:
        return
    items = _items(fresh)
    kept = [i for i in items if now - i[1] < _FRESH_SESSION_S]
    if len(kept) != len(items):
        _save_sessions(conn, scr, kept)


def watched(conn, scr: dict, now: float | None = None, force: bool = False) -> None:
    now = time.time() if now is None else now
    if not force and scr["watched_at"] is not None and now - scr["watched_at"] < _WATCH_WRITE_S:
        return
    conn.execute(update(ScreenDevice).where(ScreenDevice.id == scr["id"]).values(watched_at=now))
    orm.done(conn)
    scr["watched_at"] = now
