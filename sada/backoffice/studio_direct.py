"""Direct picture of a live: the mosque's Sada Studio sends it to the TVs over their own network (WebRTC).

Only the signalling goes through here: a screen's offer waits in memory, the Studio takes it with its long poll and
posts its answer. Nothing is stored in the database or logged, a restart forgets everything, and replicas do not share
it (same limits as `captions_live`). When anything is missing the screen keeps the relay (docs/screen-receiver.md).

The waits belong to asyncio: no thread and no database connection is held. Any thread may wake them.
"""

from __future__ import annotations

import asyncio
import collections
import secrets
import threading
import time
from dataclasses import dataclass, field

from fastapi.concurrency import run_in_threadpool

from . import live

MAX_SDP = 64 * 1024
ANSWER_S = 6.0  # what a screen waits for the Studio
SEEN_S = 30.0  # a Studio that asked within this delay is available
SESSION_TTL_S = 60.0  # an open session whose screen no longer polls its state
MAX_SESSIONS = 16  # per mosque; the Studio itself serves fewer and answers "full"
MAX_WAIT_S = 25.0
CHECK_S = 0.7  # the orchestrator's own scene changes are noticed this often, only while a Studio waits
CHECK_DOWN_S = 5.0


class Unavailable(Exception):
    """No Studio serves this screen directly: it reads the relay."""


class NoAnswer(Exception):
    """The Studio did not answer in time."""


class _Signal:
    """An asyncio event that any thread, or another event loop, can set."""

    def __init__(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._event = asyncio.Event()

    def set(self) -> None:
        try:
            self._loop.call_soon_threadsafe(self._event.set)
        except RuntimeError:
            pass  # that loop is over, and whoever waited with it

    def clear(self) -> None:
        self._event.clear()

    async def wait(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._event.wait(), max(0.0, seconds))
        except TimeoutError:
            pass


@dataclass
class _Session:
    id: str
    device_id: int
    screen_id: int
    offer: str = field(repr=False)
    signal: _Signal
    alive_at: float
    delivered: bool = False
    answer: str | None = field(default=None, repr=False)
    refused: bool = False


@dataclass
class _Poll:
    device_id: int
    key: str  # the orchestrator it follows (see live.snapshot_key)
    rev: int | None
    signal: _Signal
    gone: bool = False


_lock = threading.Lock()
_sessions: dict[int, dict[str, _Session]] = {}
_closed: dict[int, collections.deque[tuple[int, str]]] = {}  # (device, session) still to be told to the Studio
_seen: dict[int, tuple[float, int, bool]] = {}  # (when, device, it can serve screens)
_polls: dict[int, _Poll] = {}  # one per mosque: a new one replaces the one before


def _wake(mosque_id: int) -> None:
    poll = _polls.get(mosque_id)
    if poll is not None:
        poll.signal.set()


def _drop(mosque_id: int, session: _Session) -> None:
    """Forgets a session (lock held). The Studio is told only of what it was given."""
    if _sessions.get(mosque_id, {}).pop(session.id, None) is None:
        return
    if session.delivered and not session.refused:
        _closed.setdefault(mosque_id, collections.deque(maxlen=64)).append((session.device_id, session.id))
    session.signal.set()
    _wake(mosque_id)


def _expire(mosque_id: int, now: float) -> None:
    for s in list(_sessions.get(mosque_id, {}).values()):
        if now - s.alive_at >= SESSION_TTL_S:
            _drop(mosque_id, s)


# ------------------------------------------------------------------ screen side


def available(mosque_id: int, now: float | None = None) -> int | None:
    """The Studio device that can serve a screen now, if any."""
    now = time.monotonic() if now is None else now
    with _lock:
        at, device_id, can = _seen.get(mosque_id, (float("-inf"), 0, False))
        return device_id if can and now - at < SEEN_S else None


async def ask(mosque_id: int, device_id: int, screen_id: int, sdp: str) -> tuple[str, str]:
    """(session, SDP answer) of the Studio. Raises `Unavailable` or `NoAnswer`."""
    session = _Session(secrets.token_urlsafe(18), device_id, screen_id, sdp, _Signal(), time.monotonic())
    with _lock:
        _expire(mosque_id, session.alive_at)
        for old in list(_sessions.get(mosque_id, {}).values()):
            if old.screen_id == screen_id:  # a screen shows one picture: its new offer replaces the old one
                _drop(mosque_id, old)
        if len(_sessions.get(mosque_id, {})) >= MAX_SESSIONS:
            raise Unavailable
        _sessions.setdefault(mosque_id, {})[session.id] = session
        _wake(mosque_id)
    try:
        await session.signal.wait(ANSWER_S)
    finally:
        with _lock:
            kept = session.id in _sessions.get(mosque_id, {})
            if session.answer is None:
                _drop(mosque_id, session)
    if session.refused or not kept:
        raise Unavailable
    if session.answer is None:
        raise NoAnswer
    return session.id, session.answer


def alive(mosque_id: int, screen_id: int) -> bool:
    """The screen polled its state: its direct session stays. True when it has one open."""
    with _lock:
        mine = [s for s in _sessions.get(mosque_id, {}).values() if s.screen_id == screen_id]
        for s in mine:
            s.alive_at = time.monotonic()
        return any(s.answer is not None for s in mine)


def close(mosque_id: int, screen_id: int, session_id: str | None = None) -> None:
    """Closes one session of this screen, or all of them. Another screen's is left alone."""
    with _lock:
        for s in list(_sessions.get(mosque_id, {}).values()):
            if s.screen_id == screen_id and session_id in (None, s.id):
                _drop(mosque_id, s)


# ------------------------------------------------------------------ Studio side


def last_device(mosque_id: int) -> int | None:
    """The Studio that asked last, within `SEEN_S`."""
    with _lock:
        at, device_id, _can = _seen.get(mosque_id, (float("-inf"), 0, False))
        return device_id if time.monotonic() - at < SEEN_S else None


def answer(mosque_id: int, device_id: int, session_id: str, sdp: str | None) -> bool:
    """The Studio's answer (None: refused). False when the session is unknown, another device's, or answered."""
    with _lock:
        s = _sessions.get(mosque_id, {}).get(session_id)
        if s is None or s.device_id != device_id or s.answer is not None or s.refused:
            return False
        s.answer, s.refused = sdp, sdp is None
        s.offer = ""
        s.signal.set()
        return True


def end(mosque_id: int, device_id: int | None = None) -> None:
    """The mosque's Studio no longer publishes: nothing direct is left. Its waiting poll says so at once."""
    with _lock:
        seen = _seen.get(mosque_id)
        if device_id is not None and (seen is None or seen[1] != device_id):
            return
        _seen.pop(mosque_id, None)
        for s in list(_sessions.get(mosque_id, {}).values()):
            _drop(mosque_id, s)


def _start(mosque_id: int, poll: _Poll, can: bool) -> None:
    with _lock:
        _wake(mosque_id)  # the poll before, if any, goes home empty-handed
        _polls[mosque_id] = poll
        _seen[mosque_id] = (time.monotonic(), poll.device_id, can)
        for s in list(_sessions.get(mosque_id, {}).values()):
            if s.device_id != poll.device_id or (not can and s.answer is None):
                _drop(mosque_id, s)


def _take(mosque_id: int, device_id: int) -> tuple[list[dict], list[str]]:
    with _lock:
        _expire(mosque_id, time.monotonic())
        offers = []
        for s in _sessions.get(mosque_id, {}).values():
            if s.device_id == device_id and not s.delivered:
                s.delivered = True
                offers.append({"session": s.id, "sdp": s.offer})
        closed = [sid for did, sid in _closed.pop(mosque_id, ()) if did == device_id]
        return offers, closed


async def _watch(mosque: dict) -> None:
    """Reads the orchestrator's state while a Studio waits: one per mosque, as there is one poll per mosque. A new
    revision wakes the poll through `_moved`."""
    while True:
        st = await run_in_threadpool(live.status_cached, mosque, forcer=True)
        await asyncio.sleep(CHECK_S if st.get("ok") else CHECK_DOWN_S)


async def _hung_up(receive, poll: _Poll) -> None:
    """Waits for the end of the caller's connection. (`Request.is_disconnected` is not used: it cancels a read
    inside the application's middleware each time, which is not safe in a loop.)"""
    while (await receive())["type"] != "http.disconnect":
        pass
    poll.gone = True
    poll.signal.set()


async def events(mosque: dict, device_id: int, rev: int | None, can: bool, wait: float, receive) -> dict:
    """What the Studio must know: as soon as there is something, else after `wait` seconds.

    `receive`: the request's ASGI channel. When the caller hung up, an offer is left for its next poll."""
    mosque_id = mosque["id"]
    poll = _Poll(device_id, live.snapshot_key(mosque), rev, _Signal())
    _start(mosque_id, poll, can)
    deadline = time.monotonic() + min(MAX_WAIT_S, max(0.0, wait))
    tasks = [asyncio.create_task(_watch(mosque)), asyncio.create_task(_hung_up(receive, poll))]
    try:
        while True:
            poll.signal.clear()
            now_rev = live.snapshot_rev(mosque)
            out = {"rev": now_rev, "changed": False, "offers": [], "closed": []}
            if poll.gone or _polls.get(mosque_id) is not poll:
                return out
            out["changed"] = now_rev is not None and (rev is None or now_rev > rev)
            out["offers"], out["closed"] = _take(mosque_id, device_id)
            left = deadline - time.monotonic()
            if out["changed"] or out["offers"] or out["closed"] or left <= 0:
                return out
            await poll.signal.wait(left)
    finally:
        for task in tasks:
            task.cancel()
        with _lock:
            if _polls.get(mosque_id) is poll:
                del _polls[mosque_id]
                at_device = _seen.get(mosque_id)
                if at_device and at_device[1] == device_id:
                    _seen[mosque_id] = (time.monotonic(), device_id, can)


def _moved(key: str, rev: int) -> None:
    """A newer state of an orchestrator is known (a command, or the watcher): its Studio is told now."""
    with _lock:
        for poll in _polls.values():
            if poll.key == key and (poll.rev is None or rev > poll.rev):
                poll.signal.set()


live.on_snapshot.append(_moved)


def reset() -> None:
    """For tests."""
    with _lock:
        for store in (_sessions, _closed, _seen, _polls):
            store.clear()
