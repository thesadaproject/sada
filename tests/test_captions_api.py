"""Live captions seen from the back office: the frozen screen contract, who may write, what is accepted, expiry."""

from __future__ import annotations

import pytest
from conftest import audit_rows, client, one, update
from test_screen_receiver import bearer, mosque, other_mosque, pair, relay  # noqa: F401 — `relay` is a fixture

from sada.backoffice import captions_live, internal, live_input, models, screen_devices, setup_session
from sada.backoffice.api import screen as screen_api

RUN = "a" * 32


@pytest.fixture(autouse=True)
def _setup(monkeypatch, tmp_path):
    monkeypatch.setenv("SADA_INTERNAL_TOKEN_FILE", str(tmp_path / "internal.token"))
    monkeypatch.setattr(live_input, "current", lambda conn, m: {"mode": "push", "url": ""})
    screen_api.reset()


def enable(env, on=True, **more):
    r = client(env, "admin").ecrire("/settings/captions-screens", {"enabled": on, **more}, methode="PUT")
    assert r.status_code == 200, r.text
    return r.json()["captions"]


def send(env, n=1, segments=(), state="local", tok=None, **body):
    c = client(env, headers={internal.HEADER: tok or internal.local_token()})
    given = {"run": RUN, "n": n, "state": state, "segments": list(segments), **body}
    return c.post("/api/v1/internal/captions", json=given)


def said(text="Craignez Allah.", kind="speech", ref=None):
    return {"text": text, "kind": kind, "ref": ref}


def test_the_screen_contract(env, relay):  # noqa: F811
    cred, _sid = pair(env)
    c = bearer(env, cred)
    empty = {"enabled": False, "live": False, "khutba": False, "lang": "fr", "seq": 0, "segments": []}
    r = c.get("/api/v1/screen/captions")
    assert r.status_code == 200 and r.json() == empty and r.headers["cache-control"] == "no-store"

    enable(env)
    assert c.get("/api/v1/screen/state").json()["captions_screens"] is True
    relay.online = True
    screen_devices._health_cache.clear()
    assert send(env, 1, [said(), said("Ô vous qui croyez !", "verse", "33:70")]).status_code == 200
    body = c.get("/api/v1/screen/captions?after=0").json()
    assert (body["enabled"], body["live"], body["lang"], body["seq"]) == (True, True, "fr", 2)
    assert [set(s) for s in body["segments"]] == [{"seq", "text", "kind", "ref", "age_ms"}] * 2
    assert [(s["seq"], s["kind"], s["ref"]) for s in body["segments"]] == [(1, "speech", None), (2, "verse", "33:70")]
    assert [s["seq"] for s in c.get("/api/v1/screen/captions?after=1").json()["segments"]] == [2]
    assert c.get("/api/v1/screen/captions?after=2").json()["segments"] == []
    assert c.get("/api/v1/screen/captions?after=-1").status_code == 422

    assert send(env, 1, [said("Encore")]).status_code == 200  # the same batch again: ignored
    assert c.get("/api/v1/screen/captions").json()["seq"] == 2

    enable(env, False)  # turned off: gone at once
    off = c.get("/api/v1/screen/captions").json()
    assert off["enabled"] is False and off["segments"] == []


def engine(env, air, **said):
    c = client(env, headers={internal.HEADER: internal.local_token()})
    params = {"air": int(air), **said}
    assert c.get("/api/v1/internal/captions", params=params).status_code == 200


def test_the_screen_knows_whether_captions_are_being_produced(env, relay):  # noqa: F811
    cred, _sid = pair(env)
    c = bearer(env, cred)

    def live():
        return c.get("/api/v1/screen/state").json()["captions_live"]

    relay.online = True
    screen_devices._health_cache.clear()
    assert live() is False
    enable(env, automatic=True)
    send(env, 1)
    assert live() is False  # ready, but this is a class or a prayer
    engine(env, True)
    assert live() is True  # nothing said yet, a silence between two sentences: still true
    send(env, 2, state="untranslated")
    captions_live._produced.clear()
    assert live() is False  # only verses would come out: the picture is better
    send(env, 3)
    assert live() is True
    engine(env, False)
    assert live() is False  # the prayer begins
    engine(env, True)
    assert live() is True
    enable(env, automatic=False)
    assert live() is False  # sure texts alone, now and then: a text-only screen would stay empty
    enable(env, automatic=True)
    assert live() is True
    enable(env, False)
    assert live() is False


def test_nothing_stays_over_the_prayer(env, relay):  # noqa: F811
    cred, _sid = pair(env)
    c = bearer(env, cred)
    relay.online = True
    screen_devices._health_cache.clear()
    enable(env, automatic=True)

    def shown():
        body = c.get("/api/v1/screen/captions").json()
        return body["khutba"], [s["text"] for s in body["segments"]]

    engine(env, True)
    send(env, 1, [said("Une")])
    assert shown() == (True, ["Une"])
    engine(env, False)  # the control room goes to the prayer
    assert shown() == (False, [])
    send(env, 2, [said("En retard")])  # recognised after the change
    assert shown() == (False, [])
    engine(env, True)  # back to the imam: neither comes back
    assert shown() == (True, [])
    send(env, 3, [said("Deux")])
    assert shown() == (True, ["Deux"])


def test_the_screens_do_not_change_when_the_work_moves():
    captions_live.reset()
    captions_live.air(1, True, False, now=100.0)
    captions_live.publish(1, RUN, 1, [], "local", now=100.0)
    assert captions_live.running(1, now=101.0)
    captions_live.publish(1, "b" * 32, 1, [], "starting", now=102.0)
    assert captions_live.running(1, now=110.0)
    captions_live.air(1, True, False, now=121.5)
    assert not captions_live.running(1, now=122.0)  # it lasts: the picture comes back
    captions_live.publish(1, "b" * 32, 2, [], "studio", now=123.0)
    captions_live.air(1, True, True, now=124.0)
    captions_live.publish(1, "b" * 32, 3, [], "starting", now=125.0)  # muted, the remote session is closed
    for now in range(126, 200, 10):
        captions_live.air(1, True, True, now=now)
        assert captions_live.running(1, now=now)
    assert not captions_live.running(1, now=196 + captions_live.AIR_TTL_S)  # the orchestrator is gone
    captions_live.reset()


def test_twenty_segments_at_most_and_they_expire():
    captions_live.reset()
    for n in range(1, 31):
        captions_live.publish(1, RUN, n, [said(str(n))], "local", now=1000.0 + n)
    seq, kept = captions_live.current(1, 0, now=1031.0)
    assert seq == 30 and [s["seq"] for s in kept] == list(range(11, 31))
    assert kept[0]["age_ms"] == 20_000
    seq, kept = captions_live.current(1, 0, now=1030.0 + captions_live.TTL_S)
    assert seq == 30 and kept == []
    assert captions_live.current(2, 0) == (0, [])  # another mosque
    assert captions_live.status(1, now=1031.0) == "local"
    assert captions_live.status(1, now=1031.0 + captions_live.STATUS_TTL_S) == "off"
    captions_live.reset()


def test_nothing_is_taken_when_off_or_rehearsing(env, relay):  # noqa: F811
    assert send(env, 1, [said()]).status_code == 409
    enable(env)
    setup_session.take(env["conn"], mosque(env), None)
    assert send(env, 1, [said()]).status_code == 409
    assert captions_live.current(env["mid"]) == (0, [])


@pytest.mark.parametrize(
    "bad",
    [
        {"segments": [said("")]},
        {"segments": [said("x" * 701)]},
        {"segments": [said(kind="hadith")]},
        {"segments": [said(kind="verse")]},  # a verse without its reference
        {"segments": [said(ref="1:1")]},
        {"segments": [said()] * 9},
        {"segments": "text"},
        {"run": "../x"},
        {"n": True},
        {"state": "hacked"},
    ],
)
def test_what_an_orchestrator_sends_is_checked(env, bad):
    enable(env)
    assert send(env, **{"n": 1, "segments": [said()], **bad}).status_code == 422


def test_only_the_orchestrator_writes_and_only_for_its_mosque(env, relay):  # noqa: F811
    enable(env)
    assert client(env).post("/api/v1/internal/captions", json={}).status_code == 403
    assert client(env).get("/api/v1/internal/captions").status_code == 403
    cred, _sid = pair(env)
    assert bearer(env, cred).post("/api/v1/internal/captions", json={}).status_code == 403

    other_mosque(env)
    assert send(env).status_code == 403  # several mosques: the shared token names nobody
    theirs = one(env["conn"], models.Mosque, models.Mosque.id != env["mid"])["id"]
    update(env["conn"], models.Mosque, {"captions_screens": 1}, id=theirs)
    assert send(env, 1, [said("Pour eux")], tok=internal.new_agent_token(env["conn"], theirs)).status_code == 200
    relay.online = True
    screen_devices._health_cache.clear()
    assert bearer(env, cred).get("/api/v1/screen/captions").json()["segments"] == []


def test_the_setting(env):
    admin = client(env, "admin")
    assert admin.get("/api/v1/settings").json()["captions"] == {
        "enabled": False,
        "engine": "local",
        "automatic": False,
        "remote_translation": False,
        "remote_available": False,
        "state": "off",
    }
    assert enable(env)["enabled"] is True
    assert audit_rows(env["conn"], "ecran.soustitres.reglages")
    asked = client(env, headers={internal.HEADER: internal.local_token()}).get("/api/v1/internal/captions").json()
    assert asked.pop("studio") == {"claims": False, "working": False, "lines": [], "last": 0}
    assert asked == {"mosque_id": env["mid"], "enabled": True, "engine": "local", "machine": False, "translate": False}
    for body in (
        {"enabled": "true"},
        {"enabled": True, "engine": "x"},
        {"enabled": True, "engine": "gladia"},
        {"enabled": True, "automatic": 1},
    ):
        assert admin.ecrire("/settings/captions-screens", body, methode="PUT").status_code == 422, body
    imam = client(env, "responsable").ecrire("/settings/captions-screens", {"enabled": False}, methode="PUT")
    assert imam.status_code == 403
