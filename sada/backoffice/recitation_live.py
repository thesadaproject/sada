"""Process-local live recitation positions, relayed from the publishing Studio to Sada Screens.

Like the screen ``since`` marker, this cache is deliberately in memory: a back-office restart clears
it, and multi-replica deployments do not share positions between replicas.
"""

from __future__ import annotations

import threading
import time

TTL_S = 15.0
_lock = threading.Lock()
_positions: dict[int, dict] = {}
_last_seq: dict[tuple[int, int], int] = {}


def publish(mosque_id: int, device_id: int, seq: int, position: dict | None, now: float | None = None) -> bool:
    """Keep the newest position for this mosque; lower sequence numbers are ignored."""
    now = time.time() if now is None else now
    key = (mosque_id, device_id)
    with _lock:
        previous = _last_seq.get(key)
        if previous is not None and seq < previous:
            return False
        _last_seq[key] = seq
        _positions[mosque_id] = {
            "device_id": device_id,
            "seq": seq,
            "position": position.copy() if position is not None else None,
            "received_at": now,
        }
    return True


def current(mosque_id: int, now: float | None = None) -> dict | None:
    """Return a fresh position and its age, expiring it after 15 seconds."""
    now = time.time() if now is None else now
    with _lock:
        item = _positions.get(mosque_id)
        if item is None:
            return None
        age = now - item["received_at"]
        if age >= TTL_S:
            _positions.pop(mosque_id, None)
            return None
        return {
            "position": item["position"].copy() if item["position"] is not None else None,
            "age_ms": max(0, int(age * 1000)) if item["position"] is not None else None,
        }


def clear(mosque_id: int) -> None:
    """Forget the live position while retaining sequence fences for reconnecting devices."""
    with _lock:
        _positions.pop(mosque_id, None)


def reset() -> None:
    """Clear all process-local state (tests and process shutdown)."""
    with _lock:
        _positions.clear()
        _last_seq.clear()
