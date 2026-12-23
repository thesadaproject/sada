"""What the publishing Studio sees at the minbar, relayed to the orchestrator (process-local, like `recitation_live`).

Two durations, nothing else: no picture, no identity. They keep running between two reports, and are forgotten when the
Studio stops reporting, so a Studio that disappears never starts nor ends a session.
"""

from __future__ import annotations

import threading
import time

#: The Studio reports every 2 s, and at once when a face takes place or leaves.
TTL_S = 8.0
#: Longest duration accepted; beyond it nothing changes for the engine.
MAX_S = 86400.0
_lock = threading.Lock()
_seen: dict[int, tuple[int, float | None, float, float]] = {}


def publish(
    mosque_id: int, device_id: int, absence_s: float | None, settled_s: float, now: float | None = None
) -> None:
    with _lock:
        _seen[mosque_id] = (device_id, absence_s, settled_s, time.time() if now is None else now)


def current(mosque_id: int, now: float | None = None) -> dict | None:
    """`{"absence_s", "settled_s"}` as of now, or None when the Studio says nothing (any more)."""
    now = time.time() if now is None else now
    with _lock:
        item = _seen.get(mosque_id)
        if item is None:
            return None
        _device, absence, settled, at = item
        age = max(0.0, now - at)
        if age >= TTL_S:
            _seen.pop(mosque_id, None)
            return None
    # the absence goes on while nothing new is said; a stay is only what was really seen
    return {"absence_s": None if absence is None else round(absence + age, 2), "settled_s": settled}


def clear(mosque_id: int) -> None:
    with _lock:
        _seen.pop(mosque_id, None)


def reset() -> None:
    with _lock:
        _seen.clear()
