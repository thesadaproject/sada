"""Tear models for sada.backoffice.live status cache & remember().

Drives the real `sada.backoffice.live` cache with a virtual monotonic clock and
interleaved in-flight `_lire` calls (background `_rafraichir` and `status_cached`).
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sada.backoffice import live  # noqa: E402
from tests.tear.screens_proto import check_assert, serve_tests  # noqa: E402

MOSQUES: dict[str, dict[str, Any]] = {
    "m1": {"id": 1, "orchestrator_url": "http://orch1.local:8088"},
    "m2": {"id": 2, "orchestrator_url": "http://orch2.local:8088"},
}


class InFlight:
    def __init__(self, mosque_key: str, started_at: float):
        self.mosque_key = mosque_key
        self.started_at = started_at
        self.ready = threading.Event()
        self.result: dict[str, Any] = {"ok": False, "error": "down"}


class LiveCacheTest:
    def __init__(self, check_remember_return: bool = True, test_id: str = "live-status-cache") -> None:
        self.check_remember_return = check_remember_return
        self.test_id = test_id
        self._orig_monotonic = time.monotonic
        self._orig_lire = live._lire
        self.clock = 100.0
        self.inflight: list[InFlight] = []
        self.max_rev_seen: dict[str, int] = {}
        self.last_remember_at: dict[str, float] = {}

    def info(self) -> dict[str, Any]:
        return {
            "id": self.test_id,
            "description": "live.status_cached / remember / _rafraichir TTL & rev invariants",
            "maxSteps": 15,
            "hosts": ["live"],
        }

    def open(self, seed: int, now_ns: int, bug: str | None) -> None:
        self.close()
        self.clock = 100.0
        self.inflight = []
        self.max_rev_seen = {}
        self.last_remember_at = {}
        live._caches.clear()
        live._en_cours.clear()

        live.time.monotonic = lambda: self.clock
        self._sync_reply: dict[str, Any] = {"ok": True, "rev": 1, "state": "IDLE"}

        def fake_lire(mosque: dict, timeout: float = 1.5) -> dict:
            if threading.current_thread().name == "statut-live":
                req = InFlight(str(mosque["orchestrator_url"]), self.clock)
                self.inflight.append(req)
                req.ready.wait(timeout=2.0)
                return req.result
            return dict(self._sync_reply)

        live._lire = fake_lire

    def close(self) -> None:
        for req in self.inflight:
            req.ready.set()
        self.inflight = []
        live.time.monotonic = self._orig_monotonic
        live._lire = self._orig_lire
        live._caches.clear()
        live._en_cours.clear()

    def choices(self, now_ns: int) -> list[dict[str, Any]]:
        chs: list[dict[str, Any]] = [
            {"weight": 2, "action": {"op": "advance", "dt": 12.0}},
            {"weight": 1, "action": {"op": "advance", "dt": 2.0}},
        ]
        for m in ("m1", "m2"):
            chs.append({"weight": 2, "action": {"op": "poll", "m": m, "rev": 2}})
            if self.check_remember_return:
                chs.append({"weight": 1, "action": {"op": "poll_forced", "m": m, "rev": 3}})
            chs.append({"weight": 2, "action": {"op": "remember", "m": m, "rev": 5}})
            if self.check_remember_return:
                chs.append({"weight": 2, "action": {"op": "remember", "m": m, "rev": 3}})
                chs.append({"weight": 1, "action": {"op": "remember", "m": m, "rev": None}})
        for idx, req in enumerate(self.inflight):
            if not req.ready.is_set():
                chs.append({"weight": 3, "action": {"op": "finish_bg", "idx": idx, "ok": False}})
                chs.append({"weight": 2, "action": {"op": "finish_bg", "idx": idx, "ok": True, "rev": 1}})
                chs.append({"weight": 2, "action": {"op": "finish_bg", "idx": idx, "ok": True, "rev": 6}})
                chs.append({"weight": 2, "action": {"op": "finish_bg", "idx": idx, "ok": True, "rev": None}})
        return chs

    def _spawn_wait_bg(self, before_count: int) -> None:
        deadline = self._orig_monotonic() + 0.5
        while len(self.inflight) == before_count and self._orig_monotonic() < deadline:
            time.sleep(0.002)

    def act(self, action: dict[str, Any], now_ns: int) -> Any:
        op = action["op"]
        if op == "advance":
            self.clock += float(action["dt"])
            return {"clock": self.clock}

        if op == "poll":
            m = MOSQUES[action["m"]]
            url = str(m["orchestrator_url"])
            self._sync_reply = {"ok": True, "rev": action["rev"], "state": "KHUTBA"}
            before = len(self.inflight)
            was_in_cache = url in live._caches
            was_stale = (
                was_in_cache and self.clock - live._caches[url][0] >= live.STATUS_TTL and url not in live._en_cours
            )
            res = live.status_cached(m)
            if was_stale:
                self._spawn_wait_bg(before)
            if res.get("ok") and isinstance(res.get("rev"), int):
                self.max_rev_seen[url] = max(self.max_rev_seen.get(url, -1), res["rev"])
            return {"ok": res.get("ok"), "rev": res.get("rev")}

        if op == "poll_forced":
            m = MOSQUES[action["m"]]
            url = str(m["orchestrator_url"])
            self._sync_reply = {"ok": True, "rev": action["rev"], "state": "KHUTBA"}
            res = live.status_cached(m, forcer=True)
            if url in self.max_rev_seen and res.get("ok") and isinstance(res.get("rev"), int):
                check_assert(
                    res["rev"] >= self.max_rev_seen[url],
                    "forced-poll-no-rev-regression",
                    f"forced poll returned older rev {res['rev']} < {self.max_rev_seen[url]}",
                    expected=self.max_rev_seen[url],
                    observed=res["rev"],
                )
            if res.get("ok") and isinstance(res.get("rev"), int):
                self.max_rev_seen[url] = max(self.max_rev_seen.get(url, -1), res["rev"])
            return {"ok": res.get("ok"), "rev": res.get("rev")}

        if op == "remember":
            m = MOSQUES[action["m"]]
            url = str(m["orchestrator_url"])
            rev = action["rev"]
            raw_status: dict[str, Any] = {"state": "KHUTBA"}
            if rev is not None:
                raw_status["rev"] = rev
            res = live.remember(m, {"status": raw_status})
            self.last_remember_at[url] = self.clock
            if (
                self.check_remember_return
                and url in self.max_rev_seen
                and res is not None
                and isinstance(res.get("rev"), int)
            ):
                check_assert(
                    res["rev"] >= self.max_rev_seen[url],
                    "remember-returns-newest-rev",
                    f"live.remember returned stale rev {res['rev']} when cache already had rev {self.max_rev_seen[url]}",
                    expected=self.max_rev_seen[url],
                    observed=res["rev"],
                )
            if res is not None and isinstance(res.get("rev"), int):
                self.max_rev_seen[url] = max(self.max_rev_seen.get(url, -1), res["rev"])
            return {"ok": res.get("ok") if res else None, "rev": res.get("rev") if res else None}

        if op == "finish_bg":
            req = self.inflight[action["idx"]]
            url = req.mosque_key
            if action["ok"]:
                req.result = {"ok": True, "rev": action["rev"], "state": "IDLE"}
            else:
                req.result = {"ok": False, "error": "timeout"}
            req.ready.set()
            deadline = self._orig_monotonic() + 0.5
            while url in live._en_cours and self._orig_monotonic() < deadline:
                time.sleep(0.002)
            rem_at = self.last_remember_at.get(url)
            if rem_at is not None and rem_at >= req.started_at:
                cached = live._caches.get(url)
                if cached is not None:
                    check_assert(
                        cached[1].get("ok") is True,
                        "stale-bg-refresh-no-clobber-with-error",
                        f"bg refresh started at {req.started_at} overwrote remember() from {rem_at} with ok=False",
                        expected=True,
                        observed=cached[1].get("ok"),
                    )
            cached = live._caches.get(url)
            if cached is not None and not cached[1].get("ok"):
                # After a genuine outage, the orchestrator may restart with a fresh revision counter.
                self.max_rev_seen.pop(url, None)
            return {"url": url, "result": req.result}

        raise ValueError(f"unknown op {op}")

    def check(self, now_ns: int) -> None:
        for url, max_rev in self.max_rev_seen.items():
            cached = live._caches.get(url)
            if cached and cached[1].get("ok") and isinstance(cached[1].get("rev"), int):
                check_assert(
                    cached[1]["rev"] >= max_rev,
                    "cache-rev-never-regresses",
                    f"cache rev regressed to {cached[1]['rev']} < {max_rev}",
                    expected=max_rev,
                    observed=cached[1]["rev"],
                )

    def observe(self) -> Any:
        return {
            "clock": self.clock,
            "caches": {k: {"ts": v[0], "ok": v[1].get("ok"), "rev": v[1].get("rev")} for k, v in live._caches.items()},
            "en_cours": sorted(live._en_cours),
        }


if __name__ == "__main__":
    serve_tests(
        {
            "live-status-cache": LiveCacheTest(check_remember_return=True, test_id="live-status-cache"),
            "live-status-cache-ttl-race": LiveCacheTest(
                check_remember_return=False, test_id="live-status-cache-ttl-race"
            ),
        }
    )
