"""Sada Screen: pairing, state, programme reads (WHEP/HLS), console, studio approval, and the walls between a
screen credential and everything else."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pytest
from conftest import PW, audit_rows, client, one, update

from sada.backoffice import app as app_module
from sada.backoffice import (
    auth,
    db,
    live,
    live_input,
    live_watch,
    models,
    recitation_live,
    screen_devices,
    setup_session,
    studio_devices,
)
from sada.backoffice.api import screen as screen_api
from sada.backoffice.api import studio as studio_api
from sada.backoffice.throttle import SlidingWindow
from sada.surahs import SURAHS


@pytest.fixture(autouse=True)
def _setup(monkeypatch, tmp_path):
    monkeypatch.setenv("SADA_INTERNAL_TOKEN_FILE", str(tmp_path / "internal.token"))
    monkeypatch.setattr(live_input, "current", lambda conn, m: {"mode": "push", "url": ""})
    studio_api.reset()
    screen_api.reset()


class Relay:
    """The relay as the screen routes see it: is the programme on, and what was asked of it."""

    def __init__(self):
        self.online: bool | None = False  # None: the relay's API does not answer
        self.offers: list[str] = []
        self.closed: list[tuple[str, str]] = []
        self.patched: list[tuple[str, str]] = []
        self.hls: list[tuple[str, str]] = []
        self.whep_status = 201
        self.down = False
        self.n = 0


@pytest.fixture
def relay(monkeypatch):
    r = Relay()

    def health(path, timeout=1.0):
        return None if r.online is None else {"online": r.online, "readers": 0, "kbps": None}

    async def whep_offer(path, sdp):
        if r.down:
            raise live_watch.RelayUnavailable("down")
        r.offers.append(path)
        if r.whep_status != 201:
            return r.whep_status, b"", None
        r.n += 1
        return 201, b"v=0 answer", f"sess-{r.n:04d}-abcdef"

    async def whep_close(path, session):
        r.closed.append((path, session))
        return 200

    async def whep_patch(path, session, body, ctype):
        r.patched.append((path, session))
        return 204

    async def hls_file(path, name, session=None):
        r.hls.append((path, name))
        return 200, b"#EXTM3U", "application/vnd.apple.mpegurl"

    monkeypatch.setattr(live_watch, "health", health)
    monkeypatch.setattr(live_watch, "whep_offer", whep_offer)
    monkeypatch.setattr(live_watch, "whep_close", whep_close)
    monkeypatch.setattr(live_watch, "whep_patch", whep_patch)
    monkeypatch.setattr(live_watch, "hls_file", hls_file)
    return r


# ------------------------------------------------------------------ helpers


def start(env, **body):
    r = client(env).post("/api/v1/screen/pair/start", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def pair(env, name="Salle des sœurs", user="responsable"):
    """Full pairing from the console: returns (screen bearer, screen id)."""
    s = start(env)
    r = client(env, user).ecrire("/screen/devices/pair", {"user_code": s["user_code"], "name": name})
    assert r.status_code == 200, r.text
    poll = client(env).post("/api/v1/screen/pair/poll", json={"device_code": s["device_code"]})
    assert poll.status_code == 200, poll.text
    return poll.json()["device_secret"], r.json()["screen"]["id"]


def pair_studio(env, name="PC mosquée"):
    anon = client(env)
    s = anon.post("/api/v1/studio/pair/start").json()
    r = client(env, "responsable").ecrire("/studio/devices/pair", {"user_code": s["user_code"], "name": name})
    assert r.status_code == 200, r.text
    return anon.post("/api/v1/studio/pair/poll", json={"device_code": s["device_code"]}).json()["device_secret"]


def bearer(env, credential, **headers):
    return client(env, headers={"Authorization": f"Bearer {credential}", **headers})


def pairing_id(env, started: dict) -> int:
    return one(env["conn"], models.ScreenPairing, device_code_hash=studio_devices._h(started["device_code"]))["id"]


def mosque(env):
    return one(env["conn"], models.Mosque, id=env["mid"])


def other_mosque(env, slug="autre"):
    conn = env["conn"]
    mid2 = db.create_mosque(conn, slug, "Autre mosquée")
    auth.create_user(conn, mid2, f"admin-{slug}", PW, "admin")
    return mid2


def prog_path(env):
    return f"live/{live_input.slug(mosque(env))}-prog"


# ------------------------------------------------------------------ pairing


def test_pairing_gives_a_screen_credential(env, relay):
    s = start(env, name="TV entrée")
    assert set(s) == {"device_code", "user_code", "expires_in", "interval"}
    assert s["expires_in"] == 600 and s["interval"] == 5
    assert len(s["user_code"]) == 9 and s["user_code"][4] == "-"
    anon = client(env)
    pending = anon.post("/api/v1/screen/pair/poll", json={"device_code": s["device_code"]})
    assert pending.status_code == 200 and pending.json()["status"] == "pending"

    r = client(env, "responsable").ecrire("/screen/devices/pair", {"user_code": s["user_code"].lower()})
    assert r.status_code == 200, r.text
    scr = r.json()["screen"]
    assert scr["name"] == "TV entrée"  # the name the receiver proposed
    assert scr["audio"] is False and scr["idle"] == "prayer_times" and scr["online"] is False
    assert set(scr) == {"id", "name", "online", "last_seen", "user_agent", "audio", "idle", "created_at", "watching"}

    poll = anon.post("/api/v1/screen/pair/poll", json={"device_code": s["device_code"]}).json()
    assert poll["status"] == "approved"
    assert poll["device_id"] == f"sscr_{scr['id']}"
    assert poll["device_secret"].startswith(f"sscr_{scr['id']}.")
    assert poll["mosque"] == {"name": "Mosquée Exemple", "slug": mosque(env)["slug"]}
    assert poll["name"] == "TV entrée"
    stored = one(env["conn"], models.ScreenDevice, id=scr["id"])
    assert stored["secret_hash"] and poll["device_secret"].split(".", 1)[1] not in str(stored)
    assert audit_rows(env["conn"], "ecran.appaire")


def test_pairing_refusals_carry_a_code(env, relay):
    admin = client(env, "responsable")
    r = admin.ecrire("/screen/devices/pair", {"user_code": "BCDF-2345", "name": "X"})
    assert r.status_code == 404 and r.json()["code"] == "unknown_code" and r.json()["error"]
    s = start(env)
    r = admin.ecrire("/screen/devices/pair", {"user_code": s["user_code"]})
    assert r.status_code == 422 and r.json()["code"] == "name_required"
    assert admin.ecrire("/screen/devices/pair", {"user_code": s["user_code"], "name": "A"}).status_code == 200
    r = admin.ecrire("/screen/devices/pair", {"user_code": s["user_code"], "name": "B"})
    assert r.status_code == 409 and r.json()["code"] == "already_used"
    s2 = start(env)
    r = admin.ecrire("/screen/devices/pair", {"user_code": s2["user_code"], "name": "a"})
    assert r.status_code == 409 and r.json()["code"] == "name_taken"
    s3 = start(env)
    update(env["conn"], models.ScreenPairing, {"expires_at": time.time() - 1}, id=pairing_id(env, s3))
    r = admin.ecrire("/screen/devices/pair", {"user_code": s3["user_code"], "name": "C"})
    assert r.status_code == 410 and r.json()["code"] == "expired"
    poll = client(env).post("/api/v1/screen/pair/poll", json={"device_code": s3["device_code"]})
    assert poll.status_code == 410 and poll.json()["status"] == "expired" and poll.json()["code"] == "expired"
    unknown = client(env).post("/api/v1/screen/pair/poll", json={"device_code": "nope"})
    assert unknown.status_code == 404 and unknown.json()["status"] == "unknown"


def test_pairing_is_rate_limited(env, relay):
    anon = client(env)
    codes = [anon.post("/api/v1/screen/pair/start", json={}).status_code for __ in range(11)]
    assert codes[:10] == [200] * 10 and codes[10] == 429
    r = anon.post("/api/v1/screen/pair/start", json={})
    assert r.json()["code"] == "rate_limited" and "Retry-After" in r.headers


def test_screen_and_studio_codes_do_not_cross(env, relay):
    """A studio code typed on the Screens page (or the reverse) is unknown: each pairing creates its own kind."""
    admin = client(env, "responsable")
    studio_code = client(env).post("/api/v1/studio/pair/start").json()["user_code"]
    r = admin.ecrire("/screen/devices/pair", {"user_code": studio_code, "name": "X"})
    assert r.status_code == 404 and r.json()["code"] == "unknown_code"
    screen_code = start(env)["user_code"]
    assert admin.ecrire("/studio/devices/pair", {"user_code": screen_code, "name": "X"}).status_code == 404


def test_console_needs_the_live_right_and_csrf(env, relay):
    s = start(env)
    imam = client(env, "imam")
    r = imam.ecrire("/screen/devices/pair", {"user_code": s["user_code"], "name": "X"})
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    assert imam.get("/api/v1/screen/devices").status_code == 403
    admin = client(env, "admin")
    r = admin.post("/api/v1/screen/devices/pair", json={"user_code": s["user_code"], "name": "X"})
    assert r.status_code == 403 and r.json()["code"] == "csrf"
    assert client(env).get("/api/v1/screen/devices").status_code == 401


# ------------------------------------------------------------------ state


def test_state_is_the_heartbeat(env, relay):
    cred, sid = pair(env)
    c = bearer(env, cred, **{"User-Agent": "Mozilla/5.0 (SMART-TV; Tizen 6.0)"})
    st = c.get("/api/v1/screen/state")
    assert st.status_code == 200, st.text
    body = st.json()
    assert body == {
        "name": "Salle des sœurs",
        "mosque": {"name": "Mosquée Exemple", "slug": mosque(env)["slug"]},
        "live": False,
        "since": None,
        "audio": False,
        "idle": "prayer_times",
        "poll_s": 5,
        "rev": 1,
        "recitation_screens": False,
        "captions_screens": False,
        "captions_live": False,
    }
    assert st.headers["cache-control"] == "no-store"
    row = one(env["conn"], models.ScreenDevice, id=sid)
    assert row["last_seen_at"] and "Tizen" in row["user_agent"]
    listed = client(env, "responsable").get("/api/v1/screen/devices").json()["screens"]
    assert listed[0]["online"] is True and "Tizen" in listed[0]["user_agent"] and listed[0]["last_seen"].endswith("Z")


def test_live_follows_the_programme_on_the_relay(env, relay, monkeypatch):
    cred, _sid = pair(env)
    c = bearer(env, cred)
    relay.online = True
    st = c.get("/api/v1/screen/state").json()
    assert st["live"] is True and st["since"].endswith("Z")
    since = st["since"]
    screen_devices._health_cache.clear()
    assert c.get("/api/v1/screen/state").json()["since"] == since  # stays put while the live goes on

    # a rehearsal (setup mode) feeds the same path: never shown on a screen
    setup_session.take(env["conn"], mosque(env), None)
    assert c.get("/api/v1/screen/state").json()["live"] is False
    env["conn"].execute(models.SetupLease.__table__.delete())
    env["conn"].commit()

    # the relay's API does not answer: the engine's own word decides
    screen_api.reset()
    relay.online = None
    monkeypatch.setattr(live, "status_cached", lambda m, **k: {"ok": True, "state": "KHUTBA"})
    assert c.get("/api/v1/screen/state").json()["live"] is True
    screen_api.reset()
    monkeypatch.setattr(live, "status_cached", lambda m, **k: {"ok": False})
    assert c.get("/api/v1/screen/state").json()["live"] is False


def test_recitation_screen_route_returns_only_fresh_numeric_position_without_heartbeat_write(env, relay):
    cred, sid = pair(env)
    c = bearer(env, cred)
    update(env["conn"], models.Mosque, {"recitation_screens": 1}, id=env["mid"])
    screen_devices.invalidate_recitation_setting(env["mid"])
    relay.online = True
    screen_devices._health_cache.clear()
    # A screen that already spoke (its first authenticated call marks it seen): polled every second, this route
    # never writes to the database.
    update(env["conn"], models.ScreenDevice, {"last_seen_at": 1000.0}, id=sid)
    before_seen = one(env["conn"], models.ScreenDevice, id=sid)["last_seen_at"]
    recitation_live.publish(env["mid"], 123, 4, {"surah": 53, "ayah": 1, "word": 7})

    r = c.get("/api/v1/screen/recitation")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["enabled"] is True and body["live"] is True
    assert body["position"] == {"surah": 53, "ayah": 1, "word": 7}
    assert isinstance(body["age_ms"], int) and body["age_ms"] >= 0
    assert one(env["conn"], models.ScreenDevice, id=sid)["last_seen_at"] == before_seen

    recitation_live.publish(env["mid"], 123, 5, {"surah": 53, "ayah": 2, "word": 1}, now=time.time() - 16)
    assert c.get("/api/v1/screen/recitation").json()["position"] is None


def test_screen_recitation_is_hidden_when_disabled_or_rehearsing(env, relay):
    cred, _sid = pair(env)
    c = bearer(env, cred)
    recitation_live.publish(env["mid"], 123, 1, {"surah": 53, "ayah": 1, "word": 1})
    assert c.get("/api/v1/screen/recitation").json() == {
        "enabled": False,
        "live": False,
        "position": None,
        "age_ms": None,
    }

    update(env["conn"], models.Mosque, {"recitation_screens": 1}, id=env["mid"])
    screen_devices.invalidate_recitation_setting(env["mid"])
    setup_session.take(env["conn"], mosque(env), None)
    rehearsal = c.get("/api/v1/screen/recitation").json()
    assert rehearsal == {"enabled": True, "live": False, "position": None, "age_ms": None}
    env["conn"].execute(models.SetupLease.__table__.delete())
    env["conn"].commit()


def test_studio_recitation_requires_its_publisher_or_setup_lease_and_fences_old_seq(env, monkeypatch):
    credential = pair_studio(env)
    studio = bearer(env, credential)
    device = studio_devices.authenticate(env["conn"], f"Bearer {credential}")
    monkeypatch.setattr(studio_api.studio_publisher, "current", lambda *_: None)
    body = {"seq": 10, "position": {"surah": 53, "ayah": 1, "word": 5}}
    refused = studio.post("/api/v1/studio/live/recitation", json=body)
    assert refused.status_code == 409 and refused.json()["code"] == "not_publishing"

    setup_session.take(env["conn"], mosque(env), device)
    accepted = studio.post("/api/v1/studio/live/recitation", json=body)
    assert accepted.status_code == 204
    older = studio.post(
        "/api/v1/studio/live/recitation",
        json={"seq": 9, "position": {"surah": 53, "ayah": 1, "word": 2}},
    )
    assert older.status_code == 204
    assert recitation_live.current(env["mid"])["position"] == body["position"]


def test_studio_recitation_validates_numeric_positions_and_rate_limits(env):
    credential = pair_studio(env)
    studio = bearer(env, credential)
    device = studio_devices.authenticate(env["conn"], f"Bearer {credential}")
    setup_session.take(env["conn"], mosque(env), device)

    for body in (
        {"seq": True, "position": None},
        {"seq": 1},
        {"seq": 1, "position": {"surah": 1, "ayah": 8, "word": 1}},
        {"seq": 1, "position": {"surah": 53, "ayah": 1, "word": 201}},
        {"seq": 1, "position": {"surah": 53, "ayah": 1, "word": 1, "text": "never"}},
    ):
        response = studio.post("/api/v1/studio/live/recitation", json=body)
        assert response.status_code == 422, (body, response.text)

    # The production limiter is four updates/second; tighten it here to make the boundary deterministic.
    studio_api._recitation_limit = SlidingWindow(1, 1)
    good = {"seq": 2, "position": {"surah": 53, "ayah": 1, "word": 1}}
    assert studio.post("/api/v1/studio/live/recitation", json=good).status_code == 204
    limited = studio.post("/api/v1/studio/live/recitation", json={**good, "seq": 3})
    assert limited.status_code == 429 and limited.json()["code"] == "rate_limited"


def test_console_changes_bump_the_revision(env, relay):
    cred, sid = pair(env)
    admin = client(env, "responsable")
    r = admin.ecrire(f"/screen/devices/{sid}", {"audio": True, "idle": "black"}, methode="PATCH")
    assert r.status_code == 200, r.text
    assert r.json()["screen"]["audio"] is True and r.json()["screen"]["idle"] == "black"
    st = bearer(env, cred).get("/api/v1/screen/state").json()
    assert st["audio"] is True and st["idle"] == "black" and st["rev"] == 2
    # the same values again: nothing changes, no new revision
    admin.ecrire(f"/screen/devices/{sid}", {"audio": True}, methode="PATCH")
    assert bearer(env, cred).get("/api/v1/screen/state").json()["rev"] == 2
    r = admin.ecrire(f"/screen/devices/{sid}", {"name": "Salle annexe"}, methode="PATCH")
    assert r.json()["screen"]["name"] == "Salle annexe"
    assert bearer(env, cred).get("/api/v1/screen/state").json()["name"] == "Salle annexe"

    for body, code in (
        ({"idle": "video"}, "bad_idle"),
        ({"audio": "yes"}, "bad_audio"),
        ({"name": "  "}, "name_required"),
    ):
        r = admin.ecrire(f"/screen/devices/{sid}", body, methode="PATCH")
        assert r.status_code == 422 and r.json()["code"] == code, body
    pair(env, name="TV entrée")
    r = admin.ecrire(f"/screen/devices/{sid}", {"name": "tv ENTRÉE"}, methode="PATCH")
    assert r.status_code == 409 and r.json()["code"] == "name_taken"
    assert audit_rows(env["conn"], "ecran.modifie")


# ------------------------------------------------------------------ programme reads


def test_whep_reads_the_programme_of_its_own_mosque(env, relay):
    cred, sid = pair(env)
    c = bearer(env, cred)
    r = c.post("/api/v1/screen/whep", content=b"v=0 offer", headers={"Content-Type": "application/sdp"})
    assert r.status_code == 201, r.text
    assert r.text == "v=0 answer" and r.headers["content-type"].startswith("application/sdp")
    loc = r.headers["location"]
    assert loc.startswith("/api/v1/screen/whep/sess-")
    assert relay.offers == [prog_path(env)]  # never a path from the request
    session = loc.rsplit("/", 1)[-1]

    ice = {"Content-Type": "application/trickle-ice-sdpfrag"}
    assert c.patch(loc, content=b"a=candidate", headers=ice).status_code == 204
    assert relay.patched == [(prog_path(env), session)]
    assert c.patch(loc, content=b"x", headers={"Content-Type": "text/plain"}).status_code == 415

    # another screen of the same mosque cannot touch this session
    cred2, _ = pair(env, name="TV entrée")
    other = bearer(env, cred2)
    assert other.patch(loc, content=b"a=candidate", headers=ice).status_code == 404
    assert other.delete(loc).status_code == 204 and relay.closed == []

    assert c.delete(loc).status_code == 204
    assert relay.closed == [(prog_path(env), session)]

    relay.whep_status = 404
    r = c.post("/api/v1/screen/whep", content=b"v=0 offer")
    assert r.status_code == 404 and r.json()["code"] == "offline"
    relay.whep_status = 500
    assert c.post("/api/v1/screen/whep", content=b"v=0 offer").status_code == 502
    relay.down = True
    r = c.post("/api/v1/screen/whep", content=b"v=0 offer")
    assert r.status_code == 502 and r.json()["code"] == "relay_unavailable"
    assert c.post("/api/v1/screen/whep", content=b"").status_code == 400


def test_hls_reads_the_programme_with_the_same_whitelist(env, relay):
    cred, sid = pair(env)
    c = bearer(env, cred)
    r = c.get("/api/v1/screen/hls/index.m3u8")
    assert r.status_code == 200 and r.text == "#EXTM3U"
    assert relay.hls == [(prog_path(env), "index.m3u8")]
    assert c.get("/api/v1/screen/hls/..%2Fsecret.m3u8").status_code == 404
    assert c.get("/api/v1/screen/hls/index.html").status_code == 404
    assert one(env["conn"], models.ScreenDevice, id=sid)["watched_at"] is not None


def test_watching_in_the_console(env, relay):
    cred, sid = pair(env)
    c = bearer(env, cred)
    admin = client(env, "responsable")
    c.get("/api/v1/screen/state")
    assert admin.get("/api/v1/screen/devices").json()["screens"][0]["watching"] is False
    relay.online = True
    screen_devices._health_cache.clear()
    c.post("/api/v1/screen/whep", content=b"v=0 offer")
    assert admin.get("/api/v1/screen/devices").json()["screens"][0]["watching"] is True
    # long after the offer, the WebRTC session is still open while the live goes on
    old = time.time() - 120
    update(env["conn"], models.ScreenDevice, {"watched_at": old}, id=sid)
    sessions = one(env["conn"], models.ScreenDevice, id=sid)["whep_sessions"]
    update(
        env["conn"],
        models.ScreenDevice,
        {"whep_sessions": sessions.replace(sessions.split(",")[1], f" {old}]]")},
        id=sid,
    )
    c.get("/api/v1/screen/state")
    assert admin.get("/api/v1/screen/devices").json()["screens"][0]["watching"] is True
    # the live ended: the relay closed every reader
    relay.online = False
    screen_api.reset()
    c.get("/api/v1/screen/state")
    assert admin.get("/api/v1/screen/devices").json()["screens"][0]["watching"] is False


# ------------------------------------------------------------------ revocation


def test_revoke_refuses_at_once_and_closes_the_sessions(env, relay):
    cred, sid = pair(env)
    c = bearer(env, cred)
    loc = c.post("/api/v1/screen/whep", content=b"v=0 offer").headers["location"]
    r = client(env, "responsable").ecrire(f"/screen/devices/{sid}/revoke")
    assert r.status_code == 200 and r.json() == {"revoked": True}
    assert relay.closed == [(prog_path(env), loc.rsplit("/", 1)[-1])]
    st = c.get("/api/v1/screen/state")
    assert st.status_code == 401 and st.json()["code"] == "revoked" and st.json()["error"]
    assert c.post("/api/v1/screen/whep", content=b"v=0 offer").status_code == 401
    assert client(env, "responsable").get("/api/v1/screen/devices").json()["screens"] == []
    assert audit_rows(env["conn"], "ecran.revoque")
    again = client(env, "responsable").ecrire(f"/screen/devices/{sid}/revoke")
    assert again.status_code == 404 and again.json()["code"] == "not_found"


def test_unpair_by_the_screen(env, relay):
    cred, sid = pair(env)
    c = bearer(env, cred)
    assert c.post("/api/v1/screen/unpair").json() == {"unpaired": True}
    assert c.get("/api/v1/screen/state").json()["code"] == "revoked"
    assert audit_rows(env["conn"], "ecran.desappaire")


def test_bad_credentials(env, relay):
    cred, sid = pair(env)
    wrong = cred.split(".")[0] + "." + "x" * 43
    for header in (None, "Bearer nope", f"Bearer {wrong}", f"Basic {cred}"):
        c = client(env, headers={"Authorization": header} if header else {})
        r = c.get("/api/v1/screen/state")
        assert r.status_code == 401 and r.json()["code"] == "invalid", header


# ------------------------------------------------------------------ walls


SCREEN_REFUSED = [
    ("POST", "/api/v1/studio/heartbeat"),
    ("POST", "/api/v1/studio/unpair"),
    ("POST", "/api/v1/studio/live/start"),
    ("POST", "/api/v1/studio/live/recitation"),
    ("GET", "/api/v1/studio/regie"),
    ("POST", "/api/v1/live/studio/token"),
    ("POST", "/api/v1/live/studio/whip"),
    ("POST", "/api/v1/live/studio/preview/whip"),
    ("GET", "/api/v1/live/regie"),
    ("POST", "/api/v1/live/watch/program/whep"),
    ("GET", "/api/v1/live/watch/program/hls/index.m3u8"),
    ("GET", "/api/v1/studio/screens/pending"),
    ("GET", "/api/v1/studio/devices"),
    ("GET", "/api/v1/screen/devices"),
    ("GET", "/api/v1/session"),
    ("GET", "/api/v1/sermons"),
]


def test_a_screen_credential_opens_nothing_else(env, relay):
    cred, _sid = pair(env)
    c = bearer(env, cred)
    for method, path in SCREEN_REFUSED:
        r = c.request(method, path, json={})
        assert r.status_code == 401, (method, path, r.status_code, r.text)


def test_a_studio_credential_opens_no_screen_route(env, relay):
    studio = bearer(env, pair_studio(env))
    assert studio.post("/api/v1/studio/heartbeat", json={}).status_code == 200  # the credential itself is good
    for method, path in (
        ("GET", "/api/v1/screen/state"),
        ("GET", "/api/v1/screen/recitation"),
        ("GET", "/api/v1/screen/captions"),
        ("POST", "/api/v1/screen/whep"),
        ("PATCH", "/api/v1/screen/whep/sess-0001-abcdef"),
        ("DELETE", "/api/v1/screen/whep/sess-0001-abcdef"),
        ("GET", "/api/v1/screen/hls/index.m3u8"),
        ("POST", "/api/v1/screen/unpair"),
    ):
        r = studio.request(method, path)
        assert r.status_code == 401 and r.json()["code"] == "invalid", (method, path)
    assert relay.offers == [] and relay.hls == []


def test_another_mosque_sees_nothing(env, relay):
    cred, sid = pair(env)
    other_mosque(env)
    stranger = client(env, "admin-autre")
    assert stranger.get("/api/v1/screen/devices").json()["screens"] == []
    r = stranger.ecrire(f"/screen/devices/{sid}", {"audio": True}, methode="PATCH")
    assert r.status_code == 404
    assert stranger.ecrire(f"/screen/devices/{sid}/revoke").status_code == 404
    assert bearer(env, cred).get("/api/v1/screen/state").status_code == 200


# ------------------------------------------------------------------ one-click approval from a studio


def test_studio_approves_a_screen_of_its_network(env, relay):
    studio = bearer(env, pair_studio(env))
    s = start(env, name="TV salle", mosque_hint=mosque(env)["slug"].upper())
    pending = studio.get("/api/v1/studio/screens/pending")
    assert pending.status_code == 200, pending.text
    items = pending.json()["pending"]
    assert len(items) == 1
    assert items[0]["user_code"] == s["user_code"] and items[0]["name"] == "TV salle"
    assert items[0]["requested_at"].endswith("Z")

    r = studio.post(f"/api/v1/studio/screens/{items[0]['id']}/approve", json={})
    assert r.status_code == 200, r.text
    assert r.json()["screen"]["name"] == "TV salle"
    poll = client(env).post("/api/v1/screen/pair/poll", json={"device_code": s["device_code"]}).json()
    assert poll["status"] == "approved" and poll["mosque"]["slug"] == mosque(env)["slug"]
    assert bearer(env, poll["device_secret"]).get("/api/v1/screen/state").status_code == 200
    entry = audit_rows(env["conn"], "ecran.appaire")[-1]
    assert entry["user_id"] is None and "PC mosquée" in entry["details"]
    # once approved: gone from the list, and not approvable again
    assert studio.get("/api/v1/studio/screens/pending").json()["pending"] == []
    r = studio.post(f"/api/v1/studio/screens/{items[0]['id']}/approve", json={})
    assert r.status_code == 409 and r.json()["code"] == "already_used"
    # its code no longer sits in clear
    assert one(env["conn"], models.ScreenPairing, id=items[0]["id"])["user_code"] == ""


def test_studio_rejects(env, relay):
    studio = bearer(env, pair_studio(env))
    s = start(env, mosque_hint=mosque(env)["slug"])
    pid = studio.get("/api/v1/studio/screens/pending").json()["pending"][0]["id"]
    assert studio.post(f"/api/v1/studio/screens/{pid}/reject").status_code == 200
    poll = client(env).post("/api/v1/screen/pair/poll", json={"device_code": s["device_code"]})
    assert poll.status_code == 410
    r = client(env, "responsable").ecrire("/screen/devices/pair", {"user_code": s["user_code"], "name": "X"})
    assert r.status_code == 409 and r.json()["code"] == "already_used"


def test_studio_sees_only_its_mosque_and_its_network(env, relay):
    slug = mosque(env)["slug"]
    studio = bearer(env, pair_studio(env))
    no_hint = start(env)
    other_hint = start(env, mosque_hint="loin")
    elsewhere = start(env, mosque_hint=slug)
    expired = start(env, mosque_hint=slug)

    def pid(s):
        return pairing_id(env, s)

    update(env["conn"], models.ScreenPairing, {"ip": "198.51.100.7"}, id=pid(elsewhere))
    update(env["conn"], models.ScreenPairing, {"expires_at": time.time() - 1}, id=pid(expired))
    assert studio.get("/api/v1/studio/screens/pending").json()["pending"] == []
    for s, status in ((no_hint, 404), (other_hint, 404), (elsewhere, 404), (expired, 410)):
        r = studio.post(f"/api/v1/studio/screens/{pid(s)}/approve", json={"name": "X"})
        assert r.status_code == status, (s, r.text)
        assert studio.post(f"/api/v1/studio/screens/{pid(s)}/reject").status_code == status
    assert r.json()["code"] == "expired"

    # another mosque's studio does not see this mosque's screens, even from the same network
    mine = start(env, mosque_hint=slug)
    other_mosque(env)
    anon = client(env)
    s = anon.post("/api/v1/studio/pair/start").json()
    r = client(env, "admin-autre").ecrire("/studio/devices/pair", {"user_code": s["user_code"], "name": "PC"})
    assert r.status_code == 200, r.text
    foreign = bearer(
        env, anon.post("/api/v1/studio/pair/poll", json={"device_code": s["device_code"]}).json()["device_secret"]
    )
    assert foreign.get("/api/v1/studio/screens/pending").json()["pending"] == []
    assert foreign.post(f"/api/v1/studio/screens/{pid(mine)}/approve", json={"name": "X"}).status_code == 404
    assert len(studio.get("/api/v1/studio/screens/pending").json()["pending"]) == 1

    # a screen credential is not a studio credential
    cred, _sid = pair(env, name="TV")
    assert bearer(env, cred).get("/api/v1/studio/screens/pending").status_code == 401
    assert bearer(env, cred).post(f"/api/v1/studio/screens/{pid(mine)}/approve", json={}).status_code == 401


# ------------------------------------------------------------------ the receiver page and the idle screen


def test_the_public_prayer_screen_may_be_framed_by_the_receiver(env):
    r = client(env).get(f"/api/v1/public/mosques/{mosque(env)['slug']}/prayer-times/page")
    assert "frame-ancestors 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "SAMEORIGIN"
    assert client(env).get("/api/v1/session").headers["x-frame-options"] == "DENY"


def test_quran_text_is_kept_by_browsers(env, monkeypatch, tmp_path):
    front = tmp_path / "dist"
    (front / "quran").mkdir(parents=True)
    (front / "index.html").write_text("<!doctype html>")
    (front / "quran" / "1.json").write_text('{"surah": 1}')
    monkeypatch.setattr(app_module, "FRONT", front)
    web = client({"app": app_module.create_app(env["path"], regen_background=False)})

    kept = web.get("/quran/1.json?v=abc")
    assert kept.json() == {"surah": 1}
    assert kept.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    again = web.get("/quran/1.json?v=abc", headers={"If-None-Match": kept.headers["ETag"]})
    assert again.status_code == 304
    assert again.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    # Without the hash, or for a file that is not there (index.html answers): never cached.
    for url in ("/quran/1.json", "/quran/2.json?v=abc", "/ecran"):
        assert web.get(url).headers["Cache-Control"] == "no-store", url


def test_quran_text_matches_its_version_and_the_surah_list():
    """The text is generated (scripts/build-quran-asset.mjs): a hand edit, or a changed file that browsers would
    keep under the old address, fails here."""
    web = Path(__file__).resolve().parents[1] / "web"
    digest = hashlib.sha256()
    for number, _ar, _latin, _en, _fr, count in SURAHS:
        body = (web / "public" / "quran" / f"{number}.json").read_bytes()
        digest.update(f"{number}.json\n".encode() + body)
        assert len(json.loads(body)["ayahs"]) == count, number
    digest.update(b"index.json\n" + (web / "public" / "quran" / "index.json").read_bytes())
    assert f'"{digest.hexdigest()[:12]}"' in (web / "src" / "screen" / "quranVersion.ts").read_text()
