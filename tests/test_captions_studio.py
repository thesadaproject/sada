"""Captions whose heavy work is done by the publishing Sada Studio: the contract of its route, the order of what is
shown, and who does the work when it comes, goes or falls behind."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from conftest import client, update
from test_captions_api import enable, send
from test_captions_engine import supervise
from test_recitation import SAMPLE_VERSES
from test_screen_receiver import bearer, mosque, pair_studio

from sada.backoffice import captions_live, captions_studio, internal, live_input, models, setup_session, studio_devices
from sada.backoffice.api import studio as studio_api
from sada.captions import draft, meaning
from sada.captions.meaning import Quran
from sada.pipeline.arabic import normalize

RUN = "c" * 16
SPEECH = "أيها المؤمنون استثمرنا في كل شيء إلا في قلوبنا"
OTHER = "نسأل الله أن يصلح أحوال الشباب في هذه البلاد"
FORMULA = "أقول قولي هذا وأستغفر الله العظيم لي ولكم"


@pytest.fixture(autouse=True)
def _setup(monkeypatch, tmp_path):
    monkeypatch.setenv("SADA_INTERNAL_TOKEN_FILE", str(tmp_path / "internal.token"))
    monkeypatch.setattr(live_input, "current", lambda conn, m: {"mode": "push", "url": ""})
    quran = Quran([{**v, "norm": normalize(v["text"])} for v in SAMPLE_VERSES], threads=1)
    monkeypatch.setattr(captions_studio, "_quran", quran)
    monkeypatch.setattr(meaning, "doubtful", lambda _arabic, _french: "")  # the answers of these tests are made up
    studio_api.reset()
    captions_live.reset()
    yield
    captions_studio.reset()
    captions_live.reset()


def heard(n, text=SPEECH, age=0.5, seconds=4.0, **more):
    return {
        "id": n, "text": text, "lang": "ar", "sure": True, "age_ms": int(age * 1000),
        "duration_ms": int(seconds * 1000), **more,
    }  # fmt: skip


class Studio:
    """One mosque's Studio and orchestrator, on a clock of our own."""

    def __init__(self, on_air=True):
        self.now, self.n, self.run, self.on_air, self.after = 1000.0, 0, RUN, on_air, 0
        self.engine()

    def engine(self, **kw):
        given = {"on_air": self.on_air, "muted": False, "warm": False, **kw}
        return captions_studio.for_engine(1, after=self.after, now=self.now, **given)

    def report(self, state="local", said=(), translated=(), n=None, after=0.1):
        self.now += after
        self.n = self.n + 1 if n is None else n
        body = {"run": self.run, "n": self.n, "state": state, "heard": list(said), "translated": list(translated)}
        return captions_studio.report(1, 7, captions_studio.parse(json.dumps(body).encode()), self.now)

    @property
    def shown(self):
        return [s["text"] for s in captions_live.current(1, now=self.now)[1]]


# ------------------------------------------------------------------ what is shown


def test_only_what_the_rules_leave_is_given_to_translate():
    s = Studio()
    verse = max(SAMPLE_VERSES, key=lambda v: len(v["text"]))
    out = s.report(said=[heard(1, FORMULA), heard(2), heard(3, verse["text"])])
    assert out["wanted"] is True and [t["text"] for t in out["translate"]] == [SPEECH]
    assert out["translate"][0]["prompt"].endswith(SPEECH) and "French" in out["translate"][0]["prompt"]
    assert len(s.shown) == 1 and s.shown[0].startswith("Je dis ces paroles")  # at once
    s.report(translated=[{"id": out["translate"][0]["id"], "text": "Nous avons investi dans tout."}])
    assert s.shown[1] == "Nous avons investi dans tout."
    assert captions_live.current(1, now=s.now)[1][2]["kind"] == "verse"
    assert captions_live.status(1, now=s.now) == "studio"


def test_sentences_stay_in_the_order_they_were_said():
    s = Studio()
    a = s.report(said=[heard(1)])["translate"][0]["id"]
    b = s.report(said=[heard(2, OTHER)])["translate"][0]["id"]
    s.report(said=[heard(3, FORMULA)])
    assert s.shown == []
    s.report(translated=[{"id": b, "text": "Qu'il guide la jeunesse."}])
    assert s.shown == []
    s.report(translated=[{"id": a, "text": "Tout sauf nos cœurs."}])
    assert [t[:7] for t in s.shown] == ["Tout sa", "Qu'il g", "Je dis "]


def test_a_translation_that_does_not_come_holds_nobody_for_long():
    s = Studio()
    asked = s.report(said=[heard(1)])["translate"][0]["id"]
    s.report(said=[heard(2, FORMULA)])
    s.report(after=captions_studio.TRANSLATION_S)
    assert len(s.shown) == 1 and s.shown[0].startswith("Je dis")
    s.report(translated=[{"id": asked, "text": "Trop tard pour cette phrase."}])
    assert len(s.shown) == 1
    # nor is it asked for a sentence said too long ago, which is still kept for the transcript
    assert s.report(said=[heard(3, OTHER, age=captions_studio.MAX_AGE_S + 1)])["translate"] == []
    assert [line["text"] for line in s.engine()["lines"]] == [SPEECH, FORMULA, OTHER]


def test_a_report_sent_twice_counts_once_and_gives_the_same_answer():
    s = Studio()
    first = s.report(said=[heard(1), heard(2, FORMULA)])
    again = s.report(said=[heard(1), heard(2, FORMULA)], n=1)
    assert again["translate"] == first["translate"]
    s.report(translated=[{"id": first["translate"][0]["id"], "text": "Une seule fois."}])
    assert len(s.shown) == 2


def test_a_noise_and_a_muted_microphone_show_nothing():
    s = Studio()
    assert s.report(said=[heard(1, "شركة النطاع للتجارة العامة", sure=False)])["translate"] == []
    s.engine(muted=True)
    assert s.report(said=[heard(2)])["translate"] == []
    s.on_air = False
    s.engine(warm=True)
    out = s.report(said=[heard(3)])
    assert (out["wanted"], out["warm"], out["translate"]) == (True, True, []) and s.shown == []
    s.engine()
    assert s.report()["wanted"] is False


def test_what_was_heard_reaches_the_draft_once():
    s = Studio()
    out = s.report(said=[heard(1, words=[["أيها", 0.0, 0.5]], levels=[40, 41], model="m", confidence=-0.2)])
    s.report(translated=[{"id": out["translate"][0]["id"], "text": "Nous avons investi."}])
    answer = s.engine()
    line = answer["lines"][0]
    assert (line["start_age_s"], line["end_age_s"]) == pytest.approx((4.6, 0.6), abs=0.02)
    assert (line["engine"], line["words"], line["levels"], line["confidence"]) == (
        "studio",
        [["أيها", 0, 0.5]],
        [40, 41],
        -0.2,
    )
    assert line["captions"] == [{"text": "Nous avons investi.", "kind": "speech", "ref": None}]
    s.after = answer["last"]
    assert s.engine()["lines"] == []


# ------------------------------------------------------------------ who does the work


def test_a_studio_that_goes_silent_or_slow_leaves_the_work():
    s = Studio()
    s.report("starting")
    assert (s.engine()["claims"], s.engine()["working"]) == (True, False)
    s.report("local")
    assert s.engine()["working"] is True
    s.report("paused")
    assert s.engine()["working"] is True
    s.now += captions_studio.SILENCE_S
    assert (s.engine()["claims"], s.engine()["working"]) == (False, False)
    # back at once: it is told to wait, so that the work does not go from one to the other and back
    out = s.report("local", said=[heard(1, FORMULA)])
    assert (out["wanted"], out["warm"]) == (False, True) and s.shown == [] and s.engine()["claims"] is False
    for _n in range(7):
        s.report("local", after=8)
        s.engine()
    assert s.report("local", after=5)["wanted"] is True and s.engine()["working"] is True
    s.report("slow")
    assert s.engine()["claims"] is False and s.report("local")["wanted"] is False


def test_getting_ready_does_not_last_for_ever():
    s = Studio()
    for _n in range(14):
        s.report("downloading", after=8)
    assert s.engine()["claims"] is False


def test_nothing_is_said_twice_when_the_studio_takes_over():
    s = Studio()
    assert captions_studio.yields(1, s.now) is True  # the orchestrator's own process was captioning
    s.report("starting")
    s.report("local", said=[heard(1, FORMULA, age=0.2, seconds=3)])  # speech the other one was on
    assert s.shown == [] and captions_studio.yields(1, s.now) is False
    s.report("local", said=[heard(2, FORMULA, age=0.1, seconds=3)], after=5)
    assert len(s.shown) == 1


def test_the_orchestrator_starts_nothing_while_the_studio_works():
    wanted = {"enabled": True, "engine": "local", "studio": {"claims": True, "working": False, "lines": [], "last": 0}}
    s, started, look = supervise(wanted)
    s.follow(True, False)
    look()
    assert started == []
    wanted["studio"] = {**wanted["studio"], "claims": False}  # silent, slow, or gone
    look(3)
    assert len(started) == 1 and started[0].lines == ["run"]
    wanted["studio"] = {**wanted["studio"], "claims": True}  # getting ready again: this machine goes on meanwhile
    look(3)
    assert started[0].returncode is None
    wanted["studio"] = {**wanted["studio"], "working": True}
    look(3)
    assert started[0].returncode == 0 and s.process is None
    look(3)
    assert len(started) == 1


def test_the_orchestrator_writes_what_the_studio_heard(tmp_path, monkeypatch):
    from sada.captions import supervisor

    monkeypatch.setattr(supervisor.time, "time", lambda: 5000.0)
    line = {"start_age_s": 10.0, "end_age_s": 6.0, "text": "كلام", "language": "ar"}
    wanted = {"enabled": True, "studio": {"claims": True, "working": True, "lines": [line], "last": 4}}
    s, _started, look = supervise(wanted)
    s.draft = lambda: str(tmp_path / draft.FILE)
    s.follow(True, False, position=(2, 100.0))
    look()
    kept = json.loads((tmp_path / draft.FILE).read_text())
    assert (kept["recording"], kept["start"], kept["end"]) == (2, 90 + supervisor.STUDIO_DELAY_S, 95)
    assert s._after == 4


def test_sure_texts_only_gives_nothing_to_translate():
    s = Studio()
    assert len(s.report(said=[heard(1)])["translate"]) == 1
    s.now, s.n = s.now + 0.1, s.n + 1
    body = {"run": RUN, "n": s.n, "state": "local", "heard": [heard(2), heard(3, FORMULA)], "translated": []}
    out = captions_studio.report(1, 7, captions_studio.parse(json.dumps(body).encode()), s.now, machine=False)
    assert out["translate"] == [] and len(s.shown) == 1  # at once: nobody waits for the sentence dropped


# ------------------------------------------------------------------ the route


@pytest.fixture
def live(env, monkeypatch):
    credential = pair_studio(env)
    device = studio_devices.authenticate(env["conn"], f"Bearer {credential}")
    holder = {"source": "device", "device_id": device["id"]}
    monkeypatch.setattr(studio_api.studio_publisher, "current", lambda *_: holder)
    enable(env)
    studio = bearer(env, credential)
    state = SimpleNamespace(n=0, holder=holder, credential=credential, device=device, studio=studio)

    def post(**body):
        state.n += 1
        given = {"run": RUN, "n": state.n, "state": "local", "heard": [], "translated": [], **body}
        return studio.post("/api/v1/studio/live/captions", json=given)

    state.post = post
    return state


def engine(env, **query):
    c = client(env, headers={internal.HEADER: internal.local_token()})
    r = c.get("/api/v1/internal/captions", params=query)
    assert r.status_code == 200, r.text
    return r.json()


def test_the_publishing_studio_only_and_when_it_is_wanted(env, live):
    assert live.post().json() == {"wanted": False, "warm": False, "translate": []}
    assert engine(env, air=1)["studio"]["working"] is True
    out = live.post(heard=[heard(1, FORMULA)])
    assert out.status_code == 200 and out.json()["wanted"] is True
    assert send(env, 5, [{"text": "De l'autre machine", "kind": "speech", "ref": None}]).status_code == 200
    assert [s["text"][:7] for s in captions_live.current(env["mid"])[1]] == ["Je dis "]

    assert client(env).post("/api/v1/studio/live/captions", json={}).status_code == 401
    setup_session.take(env["conn"], mosque(env), live.device)  # a rehearsal
    assert live.post().json()["code"] == "off"
    env["conn"].execute(models.SetupLease.__table__.delete())
    env["conn"].commit()
    live.holder["device_id"] = 999
    refused = live.post()
    assert refused.status_code == 409 and refused.json()["code"] == "not_publishing"
    live.holder.update(device_id=live.device["id"])
    enable(env, False)
    assert live.post().json()["code"] == "off" and "studio" not in engine(env, air=1)


def test_a_mosque_that_chose_the_remote_engine_keeps_it_on_the_server(env, live, monkeypatch):
    monkeypatch.setenv("SADA_LIVE_TRANSCRIPTION_KEY", "k" * 32)
    update(env["conn"], models.Mosque, {"captions_engine": "gladia"}, id=env["mid"])
    assert live.post().json()["code"] == "off" and "studio" not in engine(env, air=1)


def test_the_heartbeat_says_whether_the_studio_may_be_asked(env, live):
    beat = live.studio.post("/api/v1/studio/heartbeat", json={})
    assert beat.status_code == 200 and beat.json()["config"]["captions_local"] is True
    assert beat.json()["config"]["captions_translate"] is False  # sure texts only, unless the mosque asks for more
    enable(env, False)
    assert live.studio.post("/api/v1/studio/heartbeat", json={}).json()["config"]["captions_local"] is False


def test_what_is_not_as_agreed_is_refused(env, live):
    bad = [
        {"run": "not hex"}, {"n": 0}, {"n": True}, {"state": "remote"}, {"heard": {}}, {"heard": [heard(1)] * 5},
        {"heard": [heard(1, "")]}, {"heard": [heard(1, "ا" * 1001)]}, {"heard": [{**heard(1), "lang": "en"}]},
        {"heard": [{**heard(1), "sure": 1}]}, {"heard": [{**heard(1), "age_ms": -1}]},
        {"heard": [{**heard(1), "duration_ms": 0}]}, {"heard": [heard(1, levels=[1.5])]},
        {"heard": [heard(1, words=[["ا", 2, 1]])]}, {"heard": [heard(1, confidence="high")]},
        {"translated": [{"id": 1}]}, {"translated": [{"id": 1, "text": "x" * 2001}]},
    ]  # fmt: skip
    for body in bad:
        studio_api._captions_limit = studio_api.SlidingWindow(5, 1.0)
        r = live.post(**body)
        assert r.status_code == 422 and r.json()["code"] == "bad_captions", body
    studio_api._captions_limit = studio_api.SlidingWindow(1, 1.0)
    assert live.post().status_code == 200
    limited = live.post()
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) >= 1
