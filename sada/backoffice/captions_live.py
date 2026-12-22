"""Captions of the live, kept in memory for the time they stay on a screen.

Written by the orchestrator of the mosque, read by its paired screens. Nothing is stored or logged: a segment expires
after `TTL_S`, a restart forgets everything, and replicas do not share it (same limits as `recitation_live`).
"""

from __future__ import annotations

import collections
import threading
import time

TTL_S = 60.0
STATUS_TTL_S = 30.0
MAX_SEGMENTS = 20
STATES = ("off", "starting", "downloading", "local", "studio", "remote", "fallback", "unavailable")

_lock = threading.Lock()
_segments: dict[int, collections.deque[dict]] = {}
_seq: dict[int, int] = {}
_last: dict[int, tuple[str, int]] = {}  # newest (run, n) received from the orchestrator
_status: dict[int, tuple[float, str]] = {}


def publish(mosque_id: int, run: str, n: int, segments: list[dict], state: str, now: float | None = None) -> bool:
    """Adds what a worker just produced. A batch sent twice (lost answer) is only kept once."""
    now = time.time() if now is None else now
    with _lock:
        _status[mosque_id] = (now, state)
        last = _last.get(mosque_id)
        if last is not None and last[0] == run and n <= last[1]:
            return False
        _last[mosque_id] = (run, n)
        kept = _segments.setdefault(mosque_id, collections.deque(maxlen=MAX_SEGMENTS))
        for segment in segments:
            _seq[mosque_id] = _seq.get(mosque_id, 0) + 1
            kept.append({**segment, "seq": _seq[mosque_id], "at": now})
    return True


def current(mosque_id: int, after: int = 0, now: float | None = None) -> tuple[int, list[dict]]:
    """(latest seq, segments newer than `after`, oldest first)."""
    now = time.time() if now is None else now
    with _lock:
        kept = _segments.get(mosque_id)
        while kept and now - kept[0]["at"] >= TTL_S:
            kept.popleft()
        out = [
            {
                "seq": s["seq"],
                "text": s["text"],
                "kind": s["kind"],
                "ref": s["ref"],
                "age_ms": max(0, int((now - s["at"]) * 1000)),
            }
            for s in kept or ()
            if s["seq"] > after
        ]
        return _seq.get(mosque_id, 0), out


def status(mosque_id: int, now: float | None = None) -> str:
    """What the captions of this mosque are doing, for the console ("off" when nothing reports any more)."""
    now = time.time() if now is None else now
    with _lock:
        at, state = _status.get(mosque_id, (0.0, "off"))
        return state if now - at < STATUS_TTL_S else "off"


def clear(mosque_id: int) -> None:
    """Forgets the text (live over, setting turned off). `seq` goes on, so a screen never takes old for new."""
    with _lock:
        _segments.pop(mosque_id, None)


def reset() -> None:
    with _lock:
        for store in (_segments, _seq, _last, _status):
            store.clear()
