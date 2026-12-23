"""Direct picture Studio -> screen: the signalling through the back office, and the long poll of the Studio."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import client, update
from test_screen_receiver import bearer, mosque, other_mosque, pair, pair_studio

from sada.backoffice import live, live_input, live_watch, models, setup_session, studio_direct, studio_publisher
from sada.backoffice.api import screen as screen_api
from sada.backoffice.api import studio as studio_api

OFFER = "v=0\r\noffer"
ANSWER = "v=0\r\nanswer"
EVENTS = "/api/v1/studio/live/events"
DIRECT = "/api/v1/screen/direct"


class World:
    """The mosque's orchestrator and relay, and who publishes."""

    def __init__(self):
        self.rev, self.compositing, self.online = 5, "studio", True
        self.checks = 0

    def status(self):
        return {"state": "KHUTBA", "scene": "khutba", "rev": self.rev, "compositing": self.compositing}

    def call(self, m, method, path, params=None, timeout=3.0, json_body=None):
        if method == "GET":
            self.checks += 1
        else:
            self.rev += 1
        return {"ok": True, "message": "ok", "status": self.status()} if method != "GET" else self.status()


@pytest.fixture
def world(monkeypatch, tmp_path, env):
    monkeypatch.setenv("SADA_INTERNAL_TOKEN_FILE", str(tmp_path / "internal.token"))
    monkeypatch.setattr(live_input, "current", lambda conn, m: {"mode": "push", "url": ""})
    w = World()
    monkeypatch.setattr(live, "_call", w.call)
    monkeypatch.setattr(live, "_caches", {})
    monkeypatch.setattr(live, "_gen", {})
    monkeypatch.setattr(live_watch, "health", lambda path, timeout=1.0: {"online": w.online})
    monkeypatch.setattr(
        live_watch, "publisher_info", lambda path, *a, **k: {"ready": True, "type": "webRTCSession", "id": "x"}
    )
    monkeypatch.setattr(live_watch, "kick", lambda *a, **k: True)
    studio_api.reset()
    screen_api.reset()
    yield w
    studio_api.reset()


def device_id(credential):
    return int(credential.split(".")[0].split("_")[1])


def publish(env, credential, mid=None):
    m = mosque(env) if mid is None else {**mosque(env), "id": mid}
    studio_publisher.record(env["conn"], m, studio_publisher.Who("device", device_id=device_id(credential)))


@pytest.fixture
def studio(env, world):
    cred = pair_studio(env)
    publish(env, cred)
    return bearer(env, cred)


@pytest.fixture
def tv(env, world):
    return bearer(env, pair(env)[0])


@pytest.fixture
def pool():
    with ThreadPoolExecutor(4) as p:
        yield p


def poll(c, rev=5, direct=1, wait=0.0):
    return c.get(EVENTS, params={"rev": rev, "direct": direct, "wait": wait})


def offer(c, sdp=OFFER):
    return c.post(DIRECT, json={"sdp": sdp})


def until(check):
    end = time.monotonic() + 5
    while not (out := check()):
        assert time.monotonic() < end, "never happened"
        time.sleep(0.01)
    return out


def connect(studio, tv, pool):
    """A whole negotiation: the session's id."""
    assert poll(studio).status_code == 200
    asked = pool.submit(offer, tv)
    got = poll(studio, wait=5).json()["offers"]
    assert [o["sdp"] for o in got] == [OFFER]
    r = studio.post(f"/api/v1/studio/live/direct/{got[0]['session']}", json={"sdp": ANSWER})
    assert r.status_code == 204
    r = asked.result()
    assert r.status_code == 200 and r.json() == {"session": got[0]["session"], "sdp": ANSWER}
    return got[0]["session"]


def test_an_offer_reaches_the_waiting_studio_and_its_answer_the_screen(env, studio, tv, pool):
    poll(studio)
    waiting = pool.submit(poll, studio, wait=10)
    until(lambda: studio_direct._polls)
    start = time.monotonic()
    asked = pool.submit(offer, tv)
    got = waiting.result().json()
    assert time.monotonic() - start < 2 and got["changed"] is False and got["closed"] == []
    session = got["offers"][0]["session"]
    assert poll(studio).json()["offers"] == []  # given once
    assert studio.post(f"/api/v1/studio/live/direct/{session}", json={"sdp": ANSWER}).status_code == 204
    assert asked.result().json() == {"session": session, "sdp": ANSWER}
    # answered already
    assert studio.post(f"/api/v1/studio/live/direct/{session}", json={"sdp": ANSWER}).status_code == 404
    assert tv.delete(f"{DIRECT}/{session}").status_code == 204
    assert poll(studio).json()["closed"] == [session]
    assert poll(studio).json()["closed"] == []


def test_the_credentials_open_only_their_own_side(env, world, studio, tv):
    for c in (client(env), studio):
        assert offer(c).status_code == 401
        assert c.delete(f"{DIRECT}/abcdefghijklmnopqrst").status_code == 401
    for c in (client(env), tv):
        assert poll(c).status_code == 401
        assert c.post("/api/v1/studio/live/direct/abcdefghijklmnopqrst", json={"sdp": ANSWER}).status_code == 401


def test_a_refusal_and_a_silence(env, studio, tv, pool, monkeypatch):
    poll(studio)
    asked = pool.submit(offer, tv)
    session = poll(studio, wait=5).json()["offers"][0]["session"]
    assert studio.post(f"/api/v1/studio/live/direct/{session}", json={"refused": "full"}).status_code == 204
    r = asked.result()
    assert (r.status_code, r.json()["code"]) == (409, "unavailable")
    assert poll(studio).json()["closed"] == []

    monkeypatch.setattr(studio_direct, "ANSWER_S", 0.3)
    asked = pool.submit(offer, tv)
    session = poll(studio, wait=5).json()["offers"][0]["session"]
    r = asked.result()
    assert (r.status_code, r.json()["code"]) == (504, "timeout")
    assert studio.post(f"/api/v1/studio/live/direct/{session}", json={"sdp": ANSWER}).status_code == 404  # too late
    assert poll(studio).json()["closed"] == [session]


def test_unavailable_when_anything_is_missing(env, world, studio, tv, monkeypatch):
    def refused():
        r = offer(tv)
        assert (r.status_code, r.json()["code"]) == (409, "unavailable")

    refused()  # no Studio asked yet
    poll(studio, direct=0)
    refused()
    poll(studio)
    world.online = False
    screen_api.screen_devices._health_cache.clear()
    refused()
    world.online = True
    screen_api.screen_devices._health_cache.clear()
    world.compositing = "server"
    live.status_cached(mosque(env), forcer=True)
    refused()
    world.compositing = "studio"
    live.status_cached(mosque(env), forcer=True)
    with monkeypatch.context() as m:
        m.setattr(setup_session, "current", lambda conn, mid: {"device_id": 1})
        refused()  # a rehearsal is never shown in a prayer hall
    with monkeypatch.context() as m:
        m.setattr(studio_direct, "SEEN_S", 0.0)
        refused()  # the Studio is gone


def test_only_the_publishing_device_polls(env, world, studio, tv, pool, monkeypatch):
    session = connect(studio, tv, pool)
    second = pair_studio(env, "Autre PC")
    r = poll(bearer(env, second))
    assert (r.status_code, r.json()["code"]) == (409, "not_publishing")
    assert studio_direct.available(env["mid"])  # its refused poll changed nothing for the publishing one
    # the relay is silent: the one that was publishing still is, the other still is not
    monkeypatch.setattr(live_watch, "publisher_info", lambda *a, **k: None)
    assert poll(studio).status_code == 200 and poll(bearer(env, second)).status_code == 409
    monkeypatch.setattr(live_watch, "publisher_info", lambda *a, **k: {"ready": False, "type": "", "id": ""})
    assert poll(studio).status_code == 409
    assert studio_direct.available(env["mid"]) is None and session not in studio_direct._sessions[env["mid"]]


def test_another_mosque_never_meets_this_one(env, world, studio, tv, pool):
    session = connect(studio, tv, pool)
    mid2 = other_mosque(env)
    c2, cred2 = pair(env, "Autre écran")[0], pair_studio(env, "Autre PC")
    update(env["conn"], models.ScreenDevice, {"mosque_id": mid2}, id=int(c2.split(".")[0].split("_")[1]))
    update(env["conn"], models.Device, {"mosque_id": mid2}, id=device_id(cred2))
    publish(env, cred2, mid2)
    tv2, studio2 = bearer(env, c2), bearer(env, cred2)
    assert offer(tv2).status_code == 409  # this mosque's Studio is not theirs
    assert tv2.delete(f"{DIRECT}/{session}").status_code == 204
    assert poll(studio).json()["closed"] == []  # nothing was closed
    assert poll(studio2).json()["offers"] == []
    assert studio2.post(f"/api/v1/studio/live/direct/{session}", json={"sdp": ANSWER}).status_code == 404


def test_a_command_of_the_control_room_wakes_the_poll_at_once(env, world, studio, pool, monkeypatch):
    monkeypatch.setattr(studio_direct, "CHECK_S", 60.0)  # nothing but the command can wake it
    poll(studio)
    waiting = pool.submit(poll, studio, wait=10)
    until(lambda: studio_direct._polls)
    time.sleep(0.2)
    assert not waiting.done()
    start = time.monotonic()
    r = client(env, "responsable").ecrire("/live/scene", {"valeur": live.PICKABLE_SCENES[0]})
    assert r.status_code == 200, r.text
    got = waiting.result().json()
    assert time.monotonic() - start < 2
    assert (got["changed"], got["rev"], got["offers"]) == (True, 6, [])
    assert poll(studio, rev=6).json()["changed"] is False


def test_a_change_made_by_the_orchestrator_is_noticed_only_while_a_studio_waits(env, world, studio, pool, monkeypatch):
    monkeypatch.setattr(studio_direct, "CHECK_S", 0.05)
    poll(studio)
    waiting = pool.submit(poll, studio, wait=10)
    until(lambda: studio_direct._polls)
    world.rev = 9
    assert waiting.result().json()["rev"] == 9
    time.sleep(0.2)
    seen = world.checks
    time.sleep(0.3)
    assert world.checks == seen


def test_a_poll_ends_by_itself_and_a_new_one_replaces_it(env, studio, pool):
    poll(studio)
    start = time.monotonic()
    assert poll(studio, wait=0.4).json() == {"rev": 5, "changed": False, "offers": [], "closed": []}
    assert 0.35 < time.monotonic() - start < 3
    old = pool.submit(poll, studio, wait=10)
    until(lambda: studio_direct._polls)
    poll(studio)
    assert old.result(timeout=3).json()["offers"] == []


def test_a_wait_holds_no_database_connection(env, studio, pool, monkeypatch):
    from sada.backoffice import db

    opened = []
    real = db.connect

    def connect_(path):
        conn = real(path)
        close = conn.close
        opened.append(conn)
        monkeypatch.setattr(conn, "close", lambda: (opened.remove(conn), close()), raising=False)
        return conn

    monkeypatch.setattr(db, "connect", connect_)
    waiting = pool.submit(poll, studio, wait=1)
    until(lambda: studio_direct._polls)
    assert opened == [] and not waiting.done()
    waiting.result()


def test_a_studio_that_hung_up_takes_no_offer(env, studio, tv, pool):
    """On a real server: the application leaves in the middle of its wait, its next poll still gets the offer."""
    import socket
    import threading

    import uvicorn

    server = uvicorn.Server(uvicorn.Config(env["app"], port=0, log_level="error", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    until(lambda: server.started)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        with socket.create_connection(("127.0.0.1", port)) as s:
            auth = studio.headers["authorization"]
            head = f"GET {EVENTS}?rev=5&direct=1&wait=20 HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: {auth}\r\n\r\n"
            s.sendall(head.encode())
            until(lambda: studio_direct._polls)
        until(lambda: not studio_direct._polls)
        asked = pool.submit(offer, tv)
        got = poll(studio, wait=5).json()["offers"]
        assert len(got) == 1
        studio.post(f"/api/v1/studio/live/direct/{got[0]['session']}", json={"sdp": ANSWER})
        assert asked.result().status_code == 200
    finally:
        server.should_exit = True
        thread.join(10)


def test_a_session_ends_with_its_screen(env, world, studio, tv, pool, monkeypatch):
    first = connect(studio, tv, pool)
    second = pool.submit(offer, tv)  # the TV started again: its old session is freed
    got = poll(studio, wait=5).json()
    assert got["closed"] == [first] and len(got["offers"]) == 1
    session = got["offers"][0]["session"]
    studio.post(f"/api/v1/studio/live/direct/{session}", json={"sdp": ANSWER})
    assert second.result().status_code == 200
    # it polls its state: watching, and kept
    assert tv.get("/api/v1/screen/state").json()["live"] is True
    assert client(env, "responsable").get("/api/v1/screen/devices").json()["screens"][0]["watching"] is True
    # it stops polling: expired
    with monkeypatch.context() as m:
        m.setattr(studio_direct, "SESSION_TTL_S", 0.0)
        assert poll(studio).json()["closed"] == [session]
    # the live is over
    session = connect(studio, tv, pool)
    world.online = False
    screen_api.screen_devices._health_cache.clear()
    assert tv.get("/api/v1/screen/state").json()["live"] is False
    assert poll(studio).json()["closed"] == [session]


def test_a_removed_screen_and_a_takeover_close_the_picture(env, world, studio, tv, pool):
    session = connect(studio, tv, pool)
    sid = client(env, "responsable").get("/api/v1/screen/devices").json()["screens"][0]["id"]
    assert client(env, "responsable").ecrire(f"/screen/devices/{sid}/revoke").status_code == 200
    assert poll(studio).json()["closed"] == [session]
    assert offer(tv).status_code == 401

    other = bearer(env, pair(env, "Entrée")[0])
    session = connect(studio, other, pool)
    waiting = pool.submit(poll, studio, wait=10)
    until(lambda: studio_direct._polls)
    studio_publisher.takeover(env["conn"], mosque(env), {"id": 1}, None)
    assert waiting.result(timeout=5).json()["closed"] == [session]
    assert studio_direct.available(env["mid"]) is None


def test_bad_bodies_and_limits(env, studio, tv, caplog):
    poll(studio)
    for bad in ("", "hello", "v=0" + "x" * studio_direct.MAX_SDP):
        assert offer(tv, bad).status_code == 400
    assert tv.post(DIRECT, content=b"x" * (3 * studio_direct.MAX_SDP)).status_code == 400
    r = studio.post("/api/v1/studio/live/direct/abcdefghijklmnopqrst", json={"sdp": 3})
    assert (r.status_code, r.json()["code"]) == (400, "bad_answer")
    codes = [offer(tv, "").status_code for _n in range(20)]
    assert codes[-1] == 429
