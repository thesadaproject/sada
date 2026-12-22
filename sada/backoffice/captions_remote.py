"""Remote transcription of a live khutba (Gladia): the only place that uses the key.

The captions process asks the back office for a session and only receives a one-time address: the key stays here. A
session is opened when a khutba is on air, bounded in number and in time, and deleted at the provider once it is over
(it keeps the audio of a session until then). Its number stays in the database until the provider has deleted it, so
that a restart or an outage never leaves a khutba there. Nothing said, no key and no address is ever logged.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from urllib.parse import urlparse

import httpx
from sqlalchemy import delete, insert, or_, select, update

from .. import httpclient
from ..pipeline import remote as remote_transcription
from . import orm
from .models import CaptionsSession
from .throttle import SlidingWindow

log = logging.getLogger("sada.backoffice")

URL = "https://api.gladia.io"
REGION = "eu-west"
MODEL = "solaria-1"
TIMEOUT_S = 10.0
MAX_S = 75 * 60  # one session; a khutba lasts an hour at most
WINDOW_S = 12 * 3600.0
WINDOW_MAX_S = 3 * 3600.0  # audio time of one mosque in twelve hours: a bill never runs away
DELETE_AFTER_S = (0.0, 5.0, 30.0, 120.0)
SWEEP_S = 600.0  # then what is left is tried again this often, and at every start
GIVE_UP_S = 30 * 86400.0
_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")

_lock = threading.Lock()
_sessions: dict[int, list[dict]] = {}  # per mosque: {id, at, end}
_openings = SlidingWindow(30, 3600.0)


class Refused(Exception):
    """No session: `code` says why, in one word the captions process can act on."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _base() -> str:
    return (os.environ.get("SADA_GLADIA_URL") or URL).rstrip("/")


def request_body(translate: bool) -> dict:
    """What a session is opened with, per https://docs.gladia.io (POST /v2/live)."""
    body = {
        "encoding": "wav/pcm",
        "bit_depth": 16,
        "sample_rate": 16000,
        "channels": 1,
        "model": MODEL,
        "endpointing": 0.4,
        "maximum_duration_without_endpointing": 12,
        "language_config": {"languages": ["ar", "fr"], "code_switching": True},
        "messages_config": {
            "receive_partial_transcripts": False,
            "receive_final_transcripts": True,
            "receive_speech_events": False,
            "receive_pre_processing_events": False,
            "receive_realtime_processing_events": translate,
            "receive_post_processing_events": False,
            "receive_acknowledgments": False,
            "receive_errors": True,
            "receive_lifecycle_events": False,
        },
    }
    if translate:
        body["realtime_processing"] = {
            "translation": True,
            "translation_config": {"target_languages": ["fr"], "model": "base", "match_original_utterances": True},
        }
    return body


def _used(mosque_id: int, now: float) -> float:
    kept = [s for s in _sessions.get(mosque_id, []) if now - (s["end"] or now) < WINDOW_S]
    _sessions[mosque_id] = kept
    return sum(min(MAX_S, (s["end"] or now) - s["at"]) for s in kept)


def _call(method: str, path: str, key: str, **kwargs) -> httpx.Response:
    headers = {"x-gladia-key": key, "User-Agent": httpclient.USER_AGENT}
    return httpx.request(method, _base() + path, headers=headers, timeout=TIMEOUT_S, **kwargs)


def open_session(conn, mosque_id: int, translate: bool) -> dict:
    """{id, url, max_s} of a new session. Any earlier one of this mosque is over."""
    key = remote_transcription.live_key()
    if not key:
        raise Refused("no_key")
    close_all(conn, mosque_id)
    now = time.time()
    with _lock:
        left = WINDOW_MAX_S - _used(mosque_id, now)
    if left < 60 or _openings.hit(str(mosque_id)):
        raise Refused("limit")
    try:
        response = _call("POST", "/v2/live", key, params={"region": REGION}, json=request_body(translate))
    except httpx.HTTPError as e:
        log.warning("live captions: provider unreachable (%s)", type(e).__name__)
        raise Refused("unreachable") from None
    if response.status_code != 201:
        log.warning("live captions: session refused by the provider (HTTP %s)", response.status_code)
        raise Refused({401: "bad_key", 402: "quota", 403: "bad_key", 429: "quota"}.get(response.status_code, "refused"))
    try:
        data = response.json()
        sid, url = str(data["id"]), str(data["url"])
    except (KeyError, TypeError, ValueError):
        raise Refused("refused") from None
    secure = urlparse(url).scheme == "wss" or _base() != URL  # a test server on this machine has no certificate
    if not _ID.match(sid):
        raise Refused("refused")
    conn.execute(insert(CaptionsSession).values(id=sid, mosque_id=mosque_id, opened_at=now))
    orm.done(conn)
    if not secure:
        close_all(conn, mosque_id)
        raise Refused("refused")
    with _lock:
        _sessions.setdefault(mosque_id, []).append({"id": sid, "at": now, "end": None})
    return {"id": sid, "url": url, "max_s": int(min(MAX_S, left))}


def close_all(conn, mosque_id: int) -> None:
    """The sessions of this mosque are over: their audio is deleted at the provider, in the background."""
    now = time.time()
    with _lock:
        for s in _sessions.get(mosque_id, []):
            s["end"] = s["end"] or now
    open_here = (CaptionsSession.mosque_id == mosque_id, CaptionsSession.ended_at.is_(None))
    over = list(conn.scalars(select(CaptionsSession.id).where(*open_here)))
    if not over:
        return
    conn.execute(update(CaptionsSession).where(*open_here).values(ended_at=now))
    orm.done(conn)
    threading.Thread(target=_delete_all, args=(conn.get_bind(), over), daemon=True, name="captions-delete").start()


def _delete_all(engine, ids: list[str]) -> None:
    for wait in DELETE_AFTER_S:  # 403 while the provider is still finishing the session
        time.sleep(wait)
        ids = [sid for sid in ids if not _delete(engine, sid)]
        if not ids:
            return
    log.warning("live captions: a session could not be deleted at the provider yet, tried again later")


def _delete(engine, sid: str) -> bool:
    """Deleted at the provider, or already gone there: its number is then forgotten here."""
    key = remote_transcription.live_key()
    try:
        if not key or _call("DELETE", f"/v2/live/{sid}", key).status_code not in (200, 202, 204, 404):
            return False
        _forget(engine, sid)
        return True
    except Exception as e:  # noqa: BLE001 — provider or database away: the number stays, for the next round
        log.info("live captions: session not deleted (%s)", type(e).__name__)
        return False


def _forget(engine, sid: str) -> None:
    conn = orm.Db(engine)
    try:
        conn.execute(delete(CaptionsSession).where(CaptionsSession.id == sid))
        orm.done(conn)
    finally:
        conn.close()


def sweep(conn, now: float | None = None) -> None:
    """Deletes what an earlier attempt, or a process stopped meanwhile, left at the provider. A session that nobody
    ended is left alone for as long as it may still be used: the captions process outlives a restart from here."""
    now = time.time() if now is None else now
    over = or_(CaptionsSession.ended_at < now - sum(DELETE_AFTER_S), CaptionsSession.opened_at < now - MAX_S)
    for sid, opened in conn.execute(select(CaptionsSession.id, CaptionsSession.opened_at).where(over)).all():
        if not _delete(conn.get_bind(), sid) and now - opened > GIVE_UP_S:
            log.warning("live captions: a session of more than a month could never be deleted at the provider")
            _forget(conn.get_bind(), sid)


def reset() -> None:
    """For tests."""
    global _openings
    with _lock:
        _sessions.clear()
    _openings = SlidingWindow(30, 3600.0)
