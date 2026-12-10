"""Regression tests for bugs found by Tear models in live.py, live_watch.py, screen_devices.py, and api/screen.py."""

from __future__ import annotations

import threading
import time
from typing import Any

import httpx
import pytest
from conftest import client, one

from sada.backoffice import live, live_input, live_watch, models, screen_devices, studio_devices
from sada.backoffice.api import screen as screen_api

MOSQUE: dict[str, Any] = {"id": 1, "orchestrator_url": "http://orch-reg.local:8088"}


@pytest.fixture(autouse=True)
def _clean_caches():
    live._caches.clear()
    live._en_cours.clear()
    screen_devices.reset()
    screen_api.reset()
    yield
    live._caches.clear()
    live._en_cours.clear()
    screen_devices.reset()
    screen_api.reset()


# ------------------------------------------------------------------ live.py


def test_live_remember_returns_newest_rev_not_stale():
    """Bug 1: live.remember() must return the cached newer rev when given an older rev."""
    r5 = live.remember(MOSQUE, {"status": {"state": "KHUTBA", "rev": 5}})
    assert r5 is not None and r5["rev"] == 5
    r3 = live.remember(MOSQUE, {"status": {"state": "IDLE", "rev": 3}})
    assert r3 is not None
    assert r3["rev"] == 5
    assert r3["state"] == "KHUTBA"


def test_live_older_does_not_let_unversioned_erase_rev():
    """Bug 1b: an unversioned snapshot (rev=None) must not erase a known integer rev."""
    live.remember(MOSQUE, {"status": {"state": "KHUTBA", "rev": 5}})
    res = live.remember(MOSQUE, {"status": {"state": "IDLE"}})
    assert res is not None and res["rev"] == 5


def test_live_stale_bg_refresh_does_not_clobber_remember(monkeypatch):
    """Bug 2: a background _rafraichir started before remember() must not clobber it with ok=False."""
    clock = [100.0]
    monkeypatch.setattr(live.time, "monotonic", lambda: clock[0])
    bg_started = threading.Event()
    bg_release = threading.Event()

    def fake_lire(mosque, timeout=1.5):
        if threading.current_thread().name == "statut-live":
            bg_started.set()
            bg_release.wait(timeout=2.0)
            return {"ok": False, "error": "timeout"}
        return {"ok": True, "rev": 2, "state": "IDLE"}

    monkeypatch.setattr(live, "_lire", fake_lire)

    assert live.status_cached(MOSQUE)["rev"] == 2
    clock[0] = 112.0  # past STATUS_TTL
    assert live.status_cached(MOSQUE)["rev"] == 2  # triggers background _rafraichir
    assert bg_started.wait(timeout=1.0)

    # A command completes while the stale background refresh is still in flight
    live.remember(MOSQUE, {"status": {"state": "KHUTBA", "rev": 5}})
    bg_release.set()

    for _ in range(100):
        if MOSQUE["orchestrator_url"] not in live._en_cours:
            break
        time.sleep(0.01)
    assert MOSQUE["orchestrator_url"] not in live._en_cours
    cached = live._caches[MOSQUE["orchestrator_url"]][1]
    assert cached["ok"] is True
    assert cached["rev"] == 5


# ------------------------------------------------------------------ live_watch.py


def test_live_watch_health_works_when_monotonic_under_retry_window(monkeypatch):
    """Bug 3: time.monotonic() < API_RETRY_S (e.g. just after boot) must not disable health()."""
    monkeypatch.setattr(live_watch.time, "monotonic", lambda: 5.0)
    monkeypatch.setattr(live_watch, "_api_down_at", {} if isinstance(live_watch._api_down_at, dict) else 0.0)

    class FakeResp:
        status_code = 200

        @staticmethod
        def json():
            return {"ready": True, "readers": [], "inboundBytes": 100}

    monkeypatch.setattr(live_watch.httpx, "get", lambda *a, **k: FakeResp())
    res = live_watch.health("live/m1-prog")
    assert res is not None and res["online"] is True


def test_live_watch_remote_host_failure_does_not_block_local_relay(monkeypatch):
    """Bug 4: a failure reaching a remote host in publisher_info() must not mark the local relay down."""
    monkeypatch.setattr(live_watch.time, "monotonic", lambda: 100.0)
    monkeypatch.setattr(live_watch, "_api_down_at", {} if isinstance(live_watch._api_down_at, dict) else 0.0)

    def fake_get(url, **kw):
        if "remote.local" in url:
            raise httpx.ConnectError("unreachable")

        class FakeResp:
            status_code = 200

            @staticmethod
            def json():
                return {"ready": True, "readers": [], "inboundBytes": 100}

        return FakeResp()

    monkeypatch.setattr(live_watch.httpx, "get", fake_get)
    assert live_watch.publisher_info("live/cam", host="remote.local") is None
    res = live_watch.health("live/m1-prog")
    assert res is not None and res["online"] is True


# ------------------------------------------------------------------ screen_devices.py & api/screen.py


def _pair_screen(env, name="TV Salle"):
    anon = client(env)
    s = anon.post("/api/v1/screen/pair/start", json={"name": name}).json()
    r = client(env, "responsable").ecrire("/screen/devices/pair", {"user_code": s["user_code"], "name": name})
    assert r.status_code == 200, r.text
    poll = anon.post("/api/v1/screen/pair/poll", json={"device_code": s["device_code"]}).json()
    return s, poll["device_secret"], r.json()["screen"]["id"]


def test_whep_offer_racing_with_revoke_closes_session_and_refuses(env, monkeypatch):
    """Bug 5a: if a screen is revoked while whep_offer is in flight, the relay session is closed and 401 is returned."""
    monkeypatch.setattr(live_input, "current", lambda conn, m: {"mode": "push", "url": ""})
    _s, cred, sid = _pair_screen(env)
    closed: list[tuple[str, str]] = []

    async def fake_whep_offer(path, sdp):
        # Revoke the screen while the relay offer is in flight
        scr = one(env["conn"], models.ScreenDevice, id=sid)
        assert scr is not None
        screen_devices.revoke(env["conn"], scr, None)
        return 201, b"v=0 answer", "sess-race-123456"

    async def fake_whep_close(path, session):
        closed.append((path, session))
        return 200

    monkeypatch.setattr(live_watch, "whep_offer", fake_whep_offer)
    monkeypatch.setattr(live_watch, "whep_close", fake_whep_close)

    c = client(env, headers={"Authorization": f"Bearer {cred}"})
    r = c.post("/api/v1/screen/whep", content=b"v=0 offer", headers={"Content-Type": "application/sdp"})
    assert r.status_code == 401 and r.json()["code"] == "revoked"
    assert len(closed) == 1 and closed[0][1] == "sess-race-123456"
    row = one(env["conn"], models.ScreenDevice, id=sid)
    assert row is not None
    assert screen_devices.sessions(row) == []


def test_concurrent_whep_offers_do_not_lose_session_on_revoke(env):
    """Bug 5b: add_session must re-read whep_sessions from DB so concurrent offers don't overwrite each other."""
    _s, _cred, sid = _pair_screen(env, name="TV Concurrent")
    scr_a = one(env["conn"], models.ScreenDevice, id=sid)
    scr_b = one(env["conn"], models.ScreenDevice, id=sid)
    assert scr_a is not None and scr_b is not None
    assert screen_devices.add_session(env["conn"], scr_a, "sess-0001-abcdef") is True
    assert screen_devices.add_session(env["conn"], scr_b, "sess-0002-abcdef") is True
    row = one(env["conn"], models.ScreenDevice, id=sid)
    assert row is not None
    assert set(screen_devices.sessions(row)) == {"sess-0001-abcdef", "sess-0002-abcdef"}


def test_screen_pair_poll_cannot_reissue_after_non_heartbeat_auth(env, monkeypatch):
    """Bug 6: once a screen authenticates on HLS/WHEP, pair/poll must not reissue and overwrite its secret."""
    monkeypatch.setattr(live_input, "current", lambda conn, m: {"mode": "push", "url": ""})

    async def fake_hls(path, name, session=None):
        return 200, b"#EXTM3U", "application/vnd.apple.mpegurl"

    monkeypatch.setattr(live_watch, "hls_file", fake_hls)
    started, cred, _sid = _pair_screen(env, name="TV HLS")

    # Screen authenticates on a non-heartbeat route (HLS)
    c = client(env, headers={"Authorization": f"Bearer {cred}"})
    assert c.get("/api/v1/screen/hls/index.m3u8").status_code == 200

    # Re-polling the pairing code must now be refused (410 claimed), NOT reissue a new secret
    repoll = client(env).post("/api/v1/screen/pair/poll", json={"device_code": started["device_code"]})
    assert repoll.status_code == 410 and repoll.json()["code"] == "claimed"
    # Original credential must still work
    assert c.get("/api/v1/screen/hls/index.m3u8").status_code == 200
