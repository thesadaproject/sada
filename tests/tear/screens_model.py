"""Tear models for Sada Screen receivers (`screen_devices`, `api/screen`, `studio_devices`) and `live_watch`.

Runs against real SQLite (with full schema), real `screen_devices`, `studio_devices`, `api/screen`, and `live_watch`,
with a deterministic fake relay at the network boundary and a virtual clock.
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx

from sada.backoffice import (
    auth,
    db,
    live,
    live_input,
    live_watch,
    models,
    orm,
    screen_devices,
    setup_session,
    studio_devices,
)
from sada.backoffice.api import screen as screen_api
from tests.tear.screens_proto import check_assert, serve_tests


class FakeRelay:
    def __init__(self) -> None:
        self.online: dict[str, bool | None] = {}
        self.open_sessions: dict[str, set[str]] = {}  # path -> set of open WHEP session ids
        self.session_owner: dict[str, int] = {}  # session_id -> screen_id
        self.seq = 0

    def open_whep(self, path: str, screen_id: int) -> str:
        self.seq += 1
        sid = f"sess-{self.seq:04d}-abcdef"
        self.open_sessions.setdefault(path, set()).add(sid)
        self.session_owner[sid] = screen_id
        return sid

    def close_whep(self, path: str, sid: str) -> int:
        self.open_sessions.get(path, set()).discard(sid)
        return 200


class ScreenLifecycleTest:
    """Model test for screen pairing, WHEP sessions, revocation, rev bumps, and _live_since."""

    def __init__(self, mode: str = "all") -> None:
        self.mode = mode
        self._orig_time = time.time
        self._orig_monotonic = time.monotonic
        self._orig_health = live_watch.health
        self._orig_whep_close = live_watch.whep_close
        self._orig_live_input = live_input.current
        self._orig_status_cached = live.status_cached
        self.conn: Any = None
        self._tmpdir: tempfile.TemporaryDirectory[str] | None = None
        self._base_dir: tempfile.TemporaryDirectory[str] | None = None
        self._base_db: Path | None = None
        self.clock = 1_700_000_000.0
        self.mono = 100.0
        self.relay = FakeRelay()
        self.mosques: dict[str, dict[str, Any]] = {}
        self.users: dict[str, dict[str, Any]] = {}
        self.pairings: list[dict[str, Any]] = []
        self.screens: dict[int, dict[str, Any]] = {}  # sid -> {cred, mosque_key, revoked, last_state, used}
        self.inflight_offers: list[dict[str, Any]] = []  # {sid, path, session, scr_snapshot}
        self.live_since_seen: dict[str, float | None] = {}

    def info(self) -> dict[str, Any]:
        return {
            "id": f"screen-lifecycle-{self.mode}",
            "description": f"Screen devices, pairing, WHEP revocation & programme ({self.mode})",
            "maxSteps": 18,
            "hosts": ["screens"],
        }

    def open(self, seed: int, now_ns: int, bug: str | None) -> None:
        self.close()
        self.clock = 1_700_000_000.0
        self.mono = 100.0
        self.relay = FakeRelay()
        self.pairings = []
        self.screens = {}
        self.inflight_offers = []
        self.live_since_seen = {}

        if self._base_db is None:
            self._base_dir = tempfile.TemporaryDirectory()
            self._base_db = Path(self._base_dir.name) / "base.db"
            db.init(self._base_db)
            c0 = db.connect(self._base_db)
            m1_id = db.create_mosque(c0, "mosque-a", "Mosquée A")
            m2_id = db.create_mosque(c0, "mosque-b", "Mosquée B")
            auth.create_user(c0, m1_id, "admin-a", "MotDePasse123!", "admin")
            auth.create_user(c0, m2_id, "admin-b", "MotDePasse123!", "admin")
            c0.close()
        self._tmpdir = tempfile.TemporaryDirectory()
        db_path = Path(self._tmpdir.name) / "sada.db"
        with sqlite3.connect(self._base_db) as src, sqlite3.connect(db_path) as dst:
            src.backup(dst)
        self.conn = db.connect(db_path)
        m1_row = orm.first(self.conn, models.Mosque, slug="mosque-a")
        m2_row = orm.first(self.conn, models.Mosque, slug="mosque-b")
        assert m1_row is not None and m2_row is not None
        m1_id, m2_id = m1_row["id"], m2_row["id"]
        self.mosques = {
            "m1": orm.first(self.conn, models.Mosque, id=m1_id),
            "m2": orm.first(self.conn, models.Mosque, id=m2_id),
        }
        self.users = {
            "m1": orm.first(self.conn, models.User, username="admin-a"),
            "m2": orm.first(self.conn, models.User, username="admin-b"),
        }
        screen_devices.reset()
        screen_api.reset()

        setattr(screen_devices.time, "time", lambda: self.clock)
        setattr(screen_devices.time, "monotonic", lambda: self.mono)
        setattr(studio_devices.time, "time", lambda: self.clock)
        setattr(live_input, "current", lambda conn, m: {"mode": "push", "url": ""})
        setattr(live, "status_cached", lambda m, **k: {"ok": False})

        def fake_health(path: str | None, timeout: float = 1.0) -> dict | None:
            if not path:
                return {"online": False}
            on = self.relay.online.get(path, False)
            return None if on is None else {"online": on, "readers": 0, "kbps": None}

        async def fake_whep_close(path: str, session: str) -> int:
            return self.relay.close_whep(path, session)

        setattr(live_watch, "health", fake_health)
        setattr(live_watch, "whep_close", fake_whep_close)

    def close(self) -> None:
        setattr(screen_devices.time, "time", self._orig_time)
        setattr(screen_devices.time, "monotonic", self._orig_monotonic)
        setattr(studio_devices.time, "time", self._orig_time)
        setattr(live_watch, "health", self._orig_health)
        setattr(live_watch, "whep_close", self._orig_whep_close)
        setattr(live_input, "current", self._orig_live_input)
        setattr(live, "status_cached", self._orig_status_cached)
        screen_devices.reset()
        if self.conn is not None:
            self.conn.close()
            self.conn = None
        if self._tmpdir is not None:
            self._tmpdir.cleanup()
            self._tmpdir = None

    def choices(self, now_ns: int) -> list[dict[str, Any]]:
        chs: list[dict[str, Any]] = [
            {"weight": 2, "action": {"op": "advance", "dt": 5.0}},
            {"weight": 1, "action": {"op": "advance", "dt": 605.0}},
        ]
        if self.mode in ("all", "pairing", "whep"):
            if len(self.pairings) < 3:
                chs.append({"weight": 3, "action": {"op": "pair_start", "name": f"TV-{len(self.pairings)}"}})
            for idx, p in enumerate(self.pairings):
                chs.append({"weight": 2, "action": {"op": "pair_approve", "idx": idx, "m": "m1"}})
                chs.append({"weight": 2, "action": {"op": "pair_poll", "idx": idx}})
        if self.mode in ("all", "whep", "pairing"):
            for sid, info in self.screens.items():
                if not info["revoked"]:
                    chs.append({"weight": 2, "action": {"op": "state_poll", "sid": sid}})
                    if self.mode == "pairing":
                        chs.append({"weight": 3, "action": {"op": "hls_read", "sid": sid}})
                    else:
                        chs.append({"weight": 2, "action": {"op": "whep_start", "sid": sid}})
                        chs.append({"weight": 2, "action": {"op": "revoke", "sid": sid}})
                    chs.append({"weight": 1, "action": {"op": "console_change", "sid": sid, "audio": True}})
                    chs.append({"weight": 1, "action": {"op": "console_change", "sid": sid, "idle": "black"}})
        for idx in range(len(self.inflight_offers)):
            chs.append({"weight": 4, "action": {"op": "whep_finish", "idx": idx}})
        if self.mode in ("all", "programme"):
            for m in ("m1", "m2"):
                chs.append({"weight": 2, "action": {"op": "relay_set", "m": m, "online": True}})
                chs.append({"weight": 2, "action": {"op": "relay_set", "m": m, "online": False}})
                chs.append({"weight": 1, "action": {"op": "setup_toggle", "m": m}})
                chs.append({"weight": 2, "action": {"op": "check_programme", "m": m}})
        return chs

    def _path(self, m_key: str) -> str:
        return live_watch.path_of(self.conn, self.mosques[m_key], "program") or ""

    def act(self, action: dict[str, Any], now_ns: int) -> Any:
        op = action["op"]
        if op == "advance":
            dt = float(action["dt"])
            self.clock += dt
            self.mono += dt
            return {"clock": self.clock}

        if op == "pair_start":
            out = studio_devices.start_pairing(
                self.conn, "10.0.0.1", action["name"], now=self.clock, kind=studio_devices.SCREEN
            )
            out["created_at"] = self.clock
            out["approved"] = False
            self.pairings.append(out)
            return {"idx": len(self.pairings) - 1}

        if op == "pair_approve":
            p = self.pairings[action["idx"]]
            m_key = action["m"]
            try:
                dev = studio_devices.approve(
                    self.conn,
                    self.mosques[m_key],
                    self.users[m_key],
                    p["user_code"],
                    f"Screen-{action['idx']}",
                    now=self.clock,
                    kind=studio_devices.SCREEN,
                )
            except studio_devices.PairingError as e:
                return {"error": e.code}
            check_assert(
                not p["approved"],
                "pairing-no-double-approve",
                "pairing code approved twice",
            )
            check_assert(
                self.clock - p["created_at"] < studio_devices.PAIR_TTL_S,
                "pairing-no-approve-after-expiry",
                "expired pairing code was approved",
            )
            p["approved"] = True
            p["mosque_key"] = m_key
            p["sid"] = dev["id"]
            return {"approved": dev["id"]}

        if op == "pair_poll":
            p = self.pairings[action["idx"]]
            status, body = studio_devices.poll(
                self.conn, p["device_code"], now=self.clock, kind=studio_devices.SCREEN
            )
            if status == 200 and body.get("status") == "approved":
                sid = p["sid"]
                if sid in self.screens:
                    check_assert(
                        not self.screens[sid]["used"],
                        "pairing-no-reissue-after-use",
                        f"pair/poll reissued a new credential for screen {sid} after it already authenticated",
                        expected=False,
                        observed=True,
                    )
                    self.screens[sid]["cred"] = body["device_secret"]
                else:
                    self.screens[sid] = {
                        "cred": body["device_secret"],
                        "mosque_key": p["mosque_key"],
                        "revoked": False,
                        "last_state": None,
                        "used": False,
                    }
            return {"status": status, "state": body.get("status")}

        if op == "state_poll":
            sid = action["sid"]
            info = self.screens[sid]
            scr, mosque = screen_devices.authenticate(
                self.conn, f"Bearer {info['cred']}", ip="10.0.0.1", heartbeat=True
            )
            info["used"] = True
            on, since = screen_devices.programme(self.conn, mosque)
            if not on:
                screen_devices.forget_sessions(self.conn, scr, now=self.clock)
            st = screen_devices.state(scr, mosque, on, since)
            prev = info["last_state"]
            if prev is not None:
                changed_fields = any(st[k] != prev[k] for k in ("name", "audio", "idle"))
                if changed_fields:
                    check_assert(
                        st["rev"] > prev["rev"],
                        "rev-bumped-on-change",
                        f"screen fields changed without bumping rev ({prev['rev']} -> {st['rev']})",
                        expected=prev["rev"] + 1,
                        observed=st["rev"],
                    )
            info["last_state"] = st
            return {"live": st["live"], "rev": st["rev"]}

        if op == "console_change":
            sid = action["sid"]
            scr = orm.first(self.conn, models.ScreenDevice, id=sid)
            if scr is None or scr["revoked_at"]:
                return {"skipped": True}
            body = {k: v for k, v in action.items() if k in ("name", "audio", "idle")}
            changed, _ = screen_devices.change(self.conn, scr, body)
            return {"changed": changed}

        if op == "hls_read":
            sid = action["sid"]
            info = self.screens[sid]
            scr, _mosque = screen_devices.authenticate(self.conn, f"Bearer {info['cred']}", ip="10.0.0.1")
            screen_devices.watched(self.conn, scr, now=self.clock)
            info["used"] = True
            return {"watched": True}

        if op == "whep_start":
            # Phase 1 of POST /screen/whep: authenticate + relay whep_offer (before add_session)
            sid = action["sid"]
            info = self.screens[sid]
            scr, mosque = screen_devices.authenticate(self.conn, f"Bearer {info['cred']}", ip="10.0.0.1")
            info["used"] = True
            path = self._path(info["mosque_key"])
            sess = self.relay.open_whep(path, sid)
            self.inflight_offers.append({"sid": sid, "path": path, "session": sess, "scr": scr})
            return {"started": sess}

        if op == "whep_finish":
            # Phase 2 of POST /screen/whep: add_session after relay responded
            offer = self.inflight_offers.pop(action["idx"])
            added = screen_devices.add_session(self.conn, offer["scr"], offer["session"], now=self.clock)
            if not added:
                asyncio.run(screen_api._close_sessions(offer["path"], [offer["session"]]))
                return {"revoked_closed": offer["session"]}
            return {"added": offer["session"]}

        if op == "revoke":
            sid = action["sid"]
            info = self.screens[sid]
            scr = orm.first(self.conn, models.ScreenDevice, id=sid)
            if scr is None or scr["revoked_at"]:
                return {"skipped": True}
            open_sessions = screen_devices.sessions(scr)
            screen_devices.revoke(self.conn, scr, self.users[info["mosque_key"]]["id"])
            asyncio.run(screen_api._close_sessions(self._path(info["mosque_key"]), open_sessions))
            info["revoked"] = True
            return {"closed": len(open_sessions)}

        if op == "relay_set":
            path = self._path(action["m"])
            self.relay.online[path] = action["online"]
            return {"path": path, "online": action["online"]}

        if op == "setup_toggle":
            m = self.mosques[action["m"]]
            if setup_session.current(self.conn, m["id"]) is not None:
                self.conn.execute(models.SetupLease.__table__.delete().where(models.SetupLease.mosque_id == m["id"]))
                self.conn.commit()
                return {"setup": False}
            setup_session.take(self.conn, m, None)
            return {"setup": True}

        if op == "check_programme":
            m_key = action["m"]
            m = self.mosques[m_key]
            on, since = screen_devices.programme(self.conn, m)
            if setup_session.current(self.conn, m["id"]) is not None:
                check_assert(not on and since is None, "setup-hides-live", "setup mode must hide live")
            return {"on": on, "since": since}

        raise ValueError(f"unknown op {op}")

    def check(self, now_ns: int) -> None:
        # Only check WHEP closure when no offer is currently mid-flight (or after it finished)
        if not self.inflight_offers:
            for sid, info in self.screens.items():
                if info["revoked"]:
                    path = self._path(info["mosque_key"])
                    leaked = [
                        s for s in self.relay.open_sessions.get(path, set()) if self.relay.session_owner.get(s) == sid
                    ]
                    check_assert(
                        not leaked,
                        "revoked-screen-no-open-whep",
                        f"revoked screen {sid} still has open WHEP sessions on relay: {leaked}",
                        expected=[],
                        observed=leaked,
                    )
                    row = orm.first(self.conn, models.ScreenDevice, id=sid)
                    check_assert(
                        screen_devices.sessions(row) == [],
                        "revoked-screen-db-sessions-empty",
                        f"revoked screen {sid} still has whep_sessions in DB: {screen_devices.sessions(row)}",
                        expected=[],
                        observed=screen_devices.sessions(row),
                    )

    def observe(self) -> Any:
        return {
            "clock": self.clock,
            "screens": {sid: {"revoked": v["revoked"], "used": v["used"]} for sid, v in self.screens.items()},
            "inflight_offers": len(self.inflight_offers),
            "relay_open": {k: sorted(v) for k, v in self.relay.open_sessions.items()},
        }


class LiveWatchHealthTest:
    """Model test for live_watch.health() & publisher_info() _api_down_at behavior."""

    def __init__(self, start_mono: float = 5.0, test_id: str = "live-watch-health") -> None:
        self.start_mono = start_mono
        self.test_id = test_id
        self._orig_monotonic = live_watch.time.monotonic
        self._orig_get = live_watch.httpx.get
        self.mono = start_mono
        self.host_up: dict[str, bool] = {"127.0.0.1": True, "remote.local": True}

    def info(self) -> dict[str, Any]:
        return {
            "id": self.test_id,
            "description": "live_watch health/publisher_info boot clock and per-host backoff isolation",
            "maxSteps": 10,
            "hosts": ["live_watch"],
        }

    def open(self, seed: int, now_ns: int, bug: str | None) -> None:
        self.close()
        self.mono = self.start_mono
        self.host_up = {"127.0.0.1": True, "remote.local": True}
        live_watch._api_down_at = {}
        live_watch._samples.clear()
        setattr(live_watch.time, "monotonic", lambda: self.mono)

        def fake_get(url: str, **kw: Any) -> Any:
            host = url.split("://", 1)[1].split(":", 1)[0]
            if not self.host_up.get(host, True):
                raise httpx.ConnectError("unreachable")

            class Resp:
                status_code = 200

                @staticmethod
                def json() -> dict[str, Any]:
                    return {"ready": True, "readers": [], "inboundBytes": 1000, "source": {"type": "rtmpConn", "id": "12345678"}}

            return Resp()

        setattr(live_watch.httpx, "get", fake_get)

    def close(self) -> None:
        setattr(live_watch.time, "monotonic", self._orig_monotonic)
        setattr(live_watch.httpx, "get", self._orig_get)
        live_watch._api_down_at = {}
        live_watch._samples.clear()

    def choices(self, now_ns: int) -> list[dict[str, Any]]:
        return [
            {"weight": 2, "action": {"op": "advance", "dt": 40.0}},
            {"weight": 2, "action": {"op": "health_local"}},
            {"weight": 2, "action": {"op": "pub_remote", "up": False}},
            {"weight": 1, "action": {"op": "pub_remote", "up": True}},
        ]

    def act(self, action: dict[str, Any], now_ns: int) -> Any:
        op = action["op"]
        if op == "advance":
            self.mono += float(action["dt"])
            return {"mono": self.mono}
        if op == "health_local":
            res = live_watch.health("live/m1-prog")
            check_assert(
                res is not None and res.get("online") is True,
                "local-relay-health-not-blocked",
                f"local relay is UP (mono={self.mono}) but health() returned {res}",
                expected={"online": True},
                observed=res,
            )
            return res
        if op == "pub_remote":
            self.host_up["remote.local"] = action["up"]
            res = live_watch.publisher_info("live/cam", host="remote.local")
            return {"ok": res is not None}
        raise ValueError(op)

    def check(self, now_ns: int) -> None:
        pass

    def observe(self) -> Any:
        return {"mono": self.mono, "host_up": dict(self.host_up)}


if __name__ == "__main__":
    serve_tests(
        {
            "screen-lifecycle-pairing": ScreenLifecycleTest("pairing"),
            "screen-lifecycle-whep": ScreenLifecycleTest("whep"),
            "screen-lifecycle-programme": ScreenLifecycleTest("programme"),
            "live-watch-health": LiveWatchHealthTest(start_mono=5.0, test_id="live-watch-health"),
            "live-watch-host-isolation": LiveWatchHealthTest(start_mono=100.0, test_id="live-watch-host-isolation"),
        }
    )
