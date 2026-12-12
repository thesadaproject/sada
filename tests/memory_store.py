"""An in-memory `JobStore` for the tests of `Job` itself (the lifecycle does not depend on where state lives)."""

from __future__ import annotations

import threading

from sada.backoffice.jobs import JobStatus, JobStore


class MemoryStore(JobStore):
    def __init__(self):
        self._rows: dict[int, dict] = {}
        self._lock = threading.Lock()

    def read(self, conn, ref: dict) -> dict:
        with self._lock:
            return dict(self._rows.get(ref["id"], {}))

    def write(self, conn, ref: dict, state: JobStatus | None, error: str | None, extra: dict) -> None:
        with self._lock:
            row = self._rows.setdefault(ref["id"], {})
            row.update(extra)
            if state is not None:
                row["status"] = state.value
            if error is not None:
                row["error"] = error

    def uncaught(self, ref: dict, exc: BaseException) -> None:
        self.write(None, ref, JobStatus.FAILED, str(exc), {})
