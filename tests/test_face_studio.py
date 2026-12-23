"""The imam at the minbar as a Sada Studio sees it: from the device's report to the start of the khutba."""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest
from test_screen_receiver import bearer, mosque, pair_studio

from sada import orchestrator as orch
from sada import studio_link
from sada.backoffice import face_live, setup_session, studio_devices
from sada.backoffice.api import studio as studio_api
from sada.backoffice.throttle import SlidingWindow
from sada.state import Machine, MachineParams, Signals, State

URL = "/api/v1/studio/live/face"
GOOD = {"absence_s": 0.0, "settled_s": 5.0}


@pytest.fixture(autouse=True)
def _clean():
    studio_api.reset()
    yield
    face_live.reset()


def test_only_the_publishing_studio_is_believed(env, monkeypatch):
    credential = pair_studio(env)
    studio = bearer(env, credential)
    device = studio_devices.authenticate(env["conn"], f"Bearer {credential}")
    monkeypatch.setattr(studio_api.studio_publisher, "current", lambda *_: None)
    setup_session.take(env["conn"], mosque(env), device)  # a rehearsal never moves the real programme
    r = studio.post(URL, json=GOOD)
    assert r.status_code == 409 and r.json()["code"] == "not_publishing"
    assert face_live.current(env["mid"]) is None

    holder = {"source": "device", "device_id": device["id"]}
    monkeypatch.setattr(studio_api.studio_publisher, "current", lambda *_: holder)
    assert studio.post(URL, json=GOOD).status_code == 204
    assert face_live.current(env["mid"])["settled_s"] == 5.0
    holder["device_id"] = device["id"] + 1
    assert studio.post(URL, json=GOOD).status_code == 409


def test_the_report_is_two_durations_and_nothing_else(env):
    studio = bearer(env, pair_studio(env))
    for body in (
        {},
        {"settled_s": 1},
        {**GOOD, "image": "never"},
        {**GOOD, "settled_s": True},
        {**GOOD, "settled_s": -1},
        {**GOOD, "settled_s": None},
        {**GOOD, "absence_s": "1"},
        {**GOOD, "absence_s": 1e9},
    ):
        r = studio.post(URL, json=body)
        assert r.status_code == 422 and r.json()["code"] == "bad_face", body


def test_the_reports_are_rate_limited(env, monkeypatch):
    monkeypatch.setattr(studio_api.studio_publisher, "current", lambda *_: None)  # no relay asked: no time passes
    studio = bearer(env, pair_studio(env))
    studio_api._face_limit = SlidingWindow(1, 1)
    studio.post(URL, json=GOOD)
    assert studio.post(URL, json=GOOD).status_code == 429


def test_a_silent_studio_is_forgotten():
    face_live.publish(1, 7, 10.0, 0.0, now=100.0)
    assert face_live.current(1, now=103.0) == {"absence_s": 13.0, "settled_s": 0.0}  # the absence goes on
    assert face_live.current(1, now=108.0) is None
    face_live.publish(1, 7, None, 0.0, now=200.0)
    assert face_live.current(1, now=201.0) == {"absence_s": None, "settled_s": 0.0}


def test_the_announcement_carries_it_and_ignores_nonsense():
    parse = studio_link.Announcement.parse
    assert parse({"face": {"absence_s": 0, "settled_s": 5}}).face == (0.0, 5.0)
    assert parse({"face": {"absence_s": None, "settled_s": 0}}).face == (None, 0.0)
    assert parse({}).face is None and parse({"face": {"settled_s": "x"}}).face is None


def engine(compositing, face, own=(3.0, 9.0)):
    o = object.__new__(orch.Orchestrator)
    o.live_stage = SimpleNamespace(compositing=compositing)
    o.cfg = SimpleNamespace(face="yunet")
    watched = []
    o.faces = SimpleNamespace(absence_run=lambda: own[0], settled_run=lambda: own[1], watch=watched.append)
    o.studio_poll = SimpleNamespace(take=lambda: studio_link.Announcement(face=face), every=None)
    o.machine = SimpleNamespace(state=State.BEFORE, face_needed=lambda: True)
    return o, watched


def test_whose_eyes_the_engine_uses():
    o, _watched = engine("studio", (0.0, 5.0))
    o.cfg.face = "off"
    assert o._face_signal() == (None, None)  # switched off is switched off, the Studio's eyes too
    # IP camera, OBS: its own
    o, watched = engine("server", (0.0, 5.0))
    o._watch_faces()
    assert o._face_signal() == (3.0, 9.0) and watched == [True] and o.studio_poll.every == studio_link.POLL_S
    # a Studio that reports: the Studio's, and the stream is not decoded for nothing
    o, watched = engine("studio", (0.0, 5.0))
    o._watch_faces()
    assert o._face_signal() == (0.0, 5.0) and watched == [False] and o.studio_poll.every == studio_link.WAIT_POLL_S
    # an older Studio: the end still works from the stream, a face printed on its waiting screen starts nothing
    o, watched = engine("studio", None)
    o._watch_faces()
    assert o._face_signal() == (3.0, None) and watched == [True]


def test_a_start_undone_does_not_end_the_studio_slot():
    start = dt.datetime(2026, 12, 25, 12, 30)
    m, f = Machine([start], MachineParams()), studio_link.Follower()
    ann = studio_link.Announcement(live=True, source="schedule", type="khutba", title="Le bon voisinage")
    now, t = dt.datetime(2026, 12, 25, 12, 20), 0.0

    def run(seconds, **kw):
        nonlocal now, t
        for _ in range(seconds):
            now, t = now + dt.timedelta(seconds=1), t + 1
            s = Signals(now, t, **kw)
            m.tick(s)
            f.step(m, s, ann)

    run(9 * 60)
    run(1, voice_run=4.0, face_run=0.0, face_settled=5.0)
    assert m.state is State.KHUTBA
    run(60, face_run=60.0, silence_run=60.0)
    assert m.state is State.BEFORE
    run(2, voice_run=4.0, face_run=0.0, face_settled=5.0)
    assert m.state is State.KHUTBA and m.live.title == "Le bon voisinage"  # the announcement is still attached
