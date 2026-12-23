"""Live captions through Gladia, against a server on this machine that follows its published protocol
(POST /v2/live, WebSocket messages, DELETE /v2/live/{id}). The real service is never called here."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import client, one
from sqlalchemy import select
from test_captions_api import enable
from websockets.sync.server import serve

from sada.backoffice import captions_remote, db, internal, models, setup_session
from sada.captions import gladia as remote_ears
from sada.captions.asr import Heard
from sada.captions.gladia import CHUNK_FRAMES, RemoteEars, Sent
from sada.captions.segmenter import FRAME_BYTES
from sada.captions.worker import NoSession
from sada.pipeline import remote

KEY = "gladia-tres-secret"
FRAME = b"\x01\x00" * (FRAME_BYTES // 2)


class Gladia:
    def __init__(self):
        self.status, self.key = 201, KEY
        self.opened: list[dict] = []
        self.deleted: list[str] = []
        self.heard = 0
        self.stopped = self.connections = 0
        self.cut_after = 0  # closes the first connection abruptly after this many bytes
        self.translate = False
        self.delete_status = [202]
        gladia = self

        class Http(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self, status, body):
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.headers.get("x-gladia-key") != gladia.key:
                    return self.answer(401, {"statusCode": 401, "message": "Unauthorized"})
                if gladia.status != 201:
                    return self.answer(gladia.status, {"statusCode": gladia.status, "message": "no"})
                gladia.opened.append({"path": self.path, "body": body})
                sid = f"45463597-20b7-4af7-b3b3-{len(gladia.opened):012d}"
                self.answer(201, {"id": sid, "created_at": "2026-12-22T00:00:00Z", "url": f"{gladia.ws}?token={sid}"})

            def do_DELETE(self):  # noqa: N802
                status = gladia.delete_status.pop(0) if len(gladia.delete_status) > 1 else gladia.delete_status[0]
                if status == 202:
                    gladia.deleted.append(self.path.rsplit("/", 1)[1])
                self.answer(status, {})

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Http)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        self.sockets = serve(self.talk, "127.0.0.1", 0)
        self.ws = f"ws://127.0.0.1:{self.sockets.socket.getsockname()[1]}/v2/live"
        for server in (self.http, self.sockets):
            threading.Thread(target=server.serve_forever, daemon=True).start()

    def talk(self, socket):
        self.connections += 1
        here = said = 0
        for message in socket:
            if isinstance(message, bytes):
                self.heard += len(message)
                here += len(message)
                if self.cut_after and self.connections == 1 and here >= self.cut_after:
                    socket.socket.close()
                    return
                if here >= 10 * CHUNK_FRAMES * FRAME_BYTES * (said + 1):
                    said += 1
                    self.say(socket, said)
            elif json.loads(message)["type"] == "stop_recording":
                self.stopped += 1
                self.say(socket, 99)
                return  # closes with 1000

    def say(self, socket, n):
        utterance = {"text": f"جملة رقم {n}", "language": "ar", "start": n, "end": n + 1, "confidence": 0.9}
        socket.send(json.dumps({"type": "transcript", "data": {"id": f"0{n}", "is_final": False, "utterance": {}}}))
        socket.send(
            json.dumps(
                {"type": "transcript", "session_id": "x", "created_at": "2026-12-22T00:00:00Z",
                 "data": {"id": f"0{n}", "is_final": True, "utterance": {**utterance, "words": []}}}
            )
        )  # fmt: skip
        if self.translate:
            data = {"utterance_id": f"0{n}", "utterance": utterance, "original_language": "ar",
                    "target_language": "fr", "translated_utterance": {**utterance, "text": f"Phrase {n}", "language": "fr"}}  # fmt: skip
            socket.send(json.dumps({"type": "translation", "session_id": "x", "error": None, "data": data}))

    def close(self):
        self.http.shutdown()
        self.sockets.shutdown()


@pytest.fixture
def gladia(monkeypatch, tmp_path):
    g = Gladia()
    monkeypatch.setenv("SADA_GLADIA_URL", g.url)
    monkeypatch.setenv("SADA_TRANSCRIPTION_CONFIG", str(tmp_path / "transcription.json"))
    monkeypatch.setenv("SADA_INTERNAL_TOKEN_FILE", str(tmp_path / "internal.token"))
    monkeypatch.delenv("SADA_LIVE_TRANSCRIPTION_KEY", raising=False)
    monkeypatch.setattr(captions_remote, "DELETE_AFTER_S", (0.0, 0.01, 0.01))
    captions_remote.reset()
    db.init(tmp_path / "remote.db")
    g.conn = db.connect(tmp_path / "remote.db")
    db.create_mosque(g.conn, "exemple", "Mosquée Exemple")
    yield g
    for thread in threading.enumerate():  # a late deletion must not reach the provider of the next test
        if thread.name == "captions-delete":
            thread.join(10)
    g.close()
    g.conn.close()
    captions_remote.reset()


def until(condition, seconds=20.0):
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        if value := condition():
            return value
        time.sleep(0.01)
    raise AssertionError("nothing happened")


# ------------------------------------------------------------------ the captions process


class Local:
    state, dropped = "local", 0

    def __init__(self):
        self.fed = 0

    def feed(self, _frame):
        self.fed += 1

    def next(self, _timeout):
        return (0.0, Heard("محلي هنا الآن", "ar"), 0, 1, None) if self.fed else None

    def gap(self):
        pass

    pause = gap


def ears(g, closed=None, **options):
    closed = closed if closed is not None else []
    given = {"translate": False, "max_lag_s": 12.0, "max_s": 60.0, "backoff": (0.02, 0.05), **options}
    opener = given.pop("open_session", lambda: captions_remote.open_session(g.conn, 1, given["translate"]))
    return RemoteEars(opener, lambda: closed.append(1), **given)


def talk(e, frames=120):
    for _n in range(frames):
        e.feed(FRAME)


def test_a_session_from_the_first_sound_to_the_pause(gladia):
    remote.save_live_key(KEY)
    closed = []
    e = ears(gladia, closed)
    time.sleep(0.1)
    assert gladia.opened == []  # nothing is on air: no session, nothing billed
    talk(e)
    _at, heard, start, end, french = until(lambda: e.next(0.05))
    assert (heard.text, heard.language, round(end - start), french) == ("جملة رقم 1", "ar", 1, None)
    assert e.state == "remote" and gladia.connections == 1
    assert len(heard.levels) == 20 and abs(end - time.monotonic()) < 10  # what the draft is aligned with
    until(lambda: gladia.heard == 120 * FRAME_BYTES)
    e.pause()
    until(lambda: closed)
    assert gladia.stopped == 1
    texts = []
    until(lambda: texts.append(item[1].text) if (item := e.next(0.01)) else "جملة رقم 99" in texts)
    time.sleep(0.05)
    assert len(gladia.opened) == 1  # paused: no new session
    talk(e)
    until(lambda: len(gladia.opened) == 2)
    e.close()


def frames(at, count, value=1000):
    return [(at + n * 0.03, value.to_bytes(2, "little", signed=True) * (FRAME_BYTES // 2)) for n in range(count)]


def test_times_are_those_of_the_capture_not_of_the_provider():
    sent = Sent()
    sent.add(frames(100.0, 100))  # 3 s, sent after a slow opening: the provider starts at 0 whenever that was
    sent.add(frames(109.0, 100))  # nothing was sent for 6 s: a cut, or a muted microphone
    start, end, levels = sent.place(0.3, 1.5)
    assert (round(start, 2), round(end, 2), len(levels)) == (100.3, 101.5, 24) and set(levels) == {60}
    start, end, _levels = sent.place(3.6, 4.5)
    assert (round(start, 2), round(end, 2)) == (109.6, 110.5)
    start, end, levels = sent.place(2.4, 3.6)  # over the hole: only what comes before it can be compared
    assert (round(start, 2), round(end, 2), len(levels)) == (102.4, 109.6, 12)
    sent.add(frames(112.0, round(remote_ears.MEMORY_S / 0.03)))
    assert sent.place(0.3, 1.5) is None


def test_a_transcript_of_forgotten_sound_carries_no_loudness(gladia):
    e = ears(gladia)
    raw = {"text": "جملة قديمة جدا", "language": "ar", "start": 5, "end": 7, "confidence": 0.9}
    e._message(json.dumps({"type": "transcript", "data": {"id": "1", "is_final": True, "utterance": raw}}), Sent())
    _at, heard, start, end, _french = e.next(0.05)
    assert heard.levels == () and round(end - start) == 2
    e.close()


def test_its_translation_comes_with_the_transcript(gladia):
    remote.save_live_key(KEY)
    gladia.translate = True
    e = ears(gladia, translate=True)
    talk(e)
    item = until(lambda: e.next(0.05))
    assert item[1].text == "جملة رقم 1" and item[4] == "Phrase 1"
    e.close()


def test_a_missing_translation_does_not_hold_the_transcript_for_ever(gladia, monkeypatch):
    monkeypatch.setattr("sada.captions.gladia.TRANSLATION_WAIT_S", 0.05)
    remote.save_live_key(KEY)
    e = ears(gladia, translate=True)
    talk(e)
    assert until(lambda: e.next(0.05))[4] is None
    e.close()


def test_a_cut_connection_resumes_the_same_session(gladia):
    remote.save_live_key(KEY)
    gladia.cut_after = 5 * CHUNK_FRAMES * FRAME_BYTES
    e = ears(gladia)

    def heard():
        talk(e, 8)
        return e.next(0.01)

    until(heard)
    assert gladia.connections == 2 and len(gladia.opened) == 1
    e.close()


@pytest.mark.parametrize("trouble", ["bad key", "quota", "network", "no key"])
def test_the_local_model_takes_over(gladia, monkeypatch, trouble):
    remote.save_live_key("" if trouble == "no key" else "wrong" if trouble == "bad key" else KEY)
    if trouble == "quota":
        gladia.status = 429
    if trouble == "network":
        monkeypatch.setenv("SADA_GLADIA_URL", "http://127.0.0.1:9")
    local = Local()
    e = ears(gladia, fallback=lambda: local)

    def heard():
        talk(e, 1)
        return e.next(0.01)

    assert until(heard)[1].text == "محلي هنا الآن"
    assert e.state == "fallback" and gladia.connections == 0
    e.close()


def test_without_a_local_model_nothing_is_shown(gladia):
    e = ears(gladia)
    talk(e)
    until(lambda: e.state == "unavailable")
    assert e.next(0.01) is None
    e.close()


def test_the_remote_time_is_bounded(gladia):
    remote.save_live_key(KEY)
    e = ears(gladia, max_s=0.3, fallback=Local)
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        talk(e, 1)
        time.sleep(0.01)
    assert len(gladia.opened) == 1 and gladia.stopped == 1 and e.state == "fallback"
    e.close()


def test_a_refusal_carries_its_code(gladia):
    def refused():
        raise NoSession("off")

    e = ears(gladia, open_session=refused, fallback=Local, backoff=(0.01, 30.0))
    talk(e)
    until(lambda: e.state == "fallback")
    e.close()


# ------------------------------------------------------------------ the back office


def ask(env, path="session"):
    c = client(env, headers={internal.HEADER: internal.local_token()})
    return c.post(f"/api/v1/internal/captions/{path}")


def choose(env, translate=False):
    body = {"enabled": True, "engine": "gladia", "remote_translation": translate, "automatic": translate}
    r = client(env, "admin").ecrire("/settings/captions-screens", body, methode="PUT")
    assert r.status_code == 200, r.text
    return r.json()["captions"]


def test_a_key_alone_never_sends_any_sound(env, gladia):
    remote.save_live_key(KEY)
    enable(env)  # captions on, local
    r = ask(env)
    assert r.status_code == 409 and r.json()["code"] == "off" and gladia.opened == []


def test_the_key_stays_in_the_back_office(env, gladia, caplog):
    admin = client(env, "admin")
    r = admin.ecrire("/platform/transcription", {"mode": "local", "live_key": KEY}, methode="PUT")
    assert r.status_code == 200 and r.json()["transcription"]["has_live_key"] is True and KEY not in r.text
    assert KEY not in admin.get("/api/v1/platform").text
    admin.ecrire("/platform/transcription", {"mode": "local", "live_key": ""}, methode="PUT")
    assert remote.live_key() == KEY  # an empty field keeps the saved one

    view = choose(env, translate=True)
    assert view["engine"] == "gladia" and view["remote_available"] is True and KEY not in json.dumps(view)
    r = ask(env)
    assert r.status_code == 200 and set(r.json()) == {"id", "url", "max_s"} and KEY not in r.text
    assert KEY not in caplog.text and "token=" not in caplog.text
    (opened,) = gladia.opened
    assert opened["path"] == "/v2/live?region=eu-west"
    body = opened["body"]
    assert (body["encoding"], body["bit_depth"], body["sample_rate"], body["channels"]) == ("wav/pcm", 16, 16000, 1)
    assert body["language_config"] == {"languages": ["ar", "fr"], "code_switching": True}
    assert body["realtime_processing"]["translation_config"]["target_languages"] == ["fr"]

    # over: deleted at the provider, once it accepts it
    gladia.delete_status = [403, 202]
    assert ask(env, "session/end").status_code == 200
    until(lambda: gladia.deleted == [r.json()["id"]])


def test_sure_texts_only_never_asks_for_a_translation(env, gladia):
    remote.save_live_key(KEY)
    body = {"enabled": True, "engine": "gladia", "remote_translation": True, "automatic": False}
    assert client(env, "admin").ecrire("/settings/captions-screens", body, methode="PUT").status_code == 200
    assert ask(env).status_code == 200 and "realtime_processing" not in gladia.opened[0]["body"]


def test_no_session_during_a_rehearsal_nor_for_a_stranger(env, gladia):
    remote.save_live_key(KEY)
    choose(env)
    assert client(env).post("/api/v1/internal/captions/session").status_code == 403
    setup_session.take(env["conn"], one(env["conn"], models.Mosque, id=env["mid"]), None)
    assert ask(env).status_code == 409 and gladia.opened == []


@pytest.mark.parametrize(("status", "code"), [(401, "bad_key"), (429, "quota"), (500, "refused")])
def test_a_refusal_of_the_provider_is_told_without_details(env, gladia, status, code):
    remote.save_live_key(KEY)
    choose(env)
    gladia.status = status
    r = ask(env)
    assert r.status_code == 503 and r.json()["code"] == code and "no" != r.json()["error"]


def test_sessions_are_limited_in_time_and_one_at_a_time(env, gladia, monkeypatch):
    remote.save_live_key(KEY)
    choose(env)
    first = ask(env).json()
    assert first["max_s"] <= captions_remote.MAX_S
    ask(env)
    until(lambda: gladia.deleted == [first["id"]])
    later = time.time() + captions_remote.MAX_S * 4
    captions_remote.close_all(env["conn"], env["mid"])
    captions_remote._sessions[env["mid"]] = [
        {"id": f"s{n}", "at": later - 5000, "end": later} for n in range(3)
    ]  # three hours already used
    r = ask(env)
    assert r.status_code == 503 and r.json()["code"] == "limit"


def kept(conn):
    return sorted(conn.scalars(select(models.CaptionsSession.id)))


def test_a_session_the_provider_did_not_delete_is_tried_again_later(env, gladia):
    remote.save_live_key(KEY)
    choose(env)
    sid = ask(env).json()["id"]
    assert kept(env["conn"]) == [sid]
    gladia.delete_status = [500]
    assert ask(env, "session/end").status_code == 200
    time.sleep(0.2)
    assert gladia.deleted == [] and kept(env["conn"]) == [sid]
    captions_remote.reset()  # the back office starts again: nothing left in its memory
    gladia.delete_status = [202]
    captions_remote.sweep(env["conn"], time.time() + 200)
    assert gladia.deleted == [sid] and kept(env["conn"]) == []


def test_a_restart_during_a_khutba_does_not_end_its_session(env, gladia):
    remote.save_live_key(KEY)
    choose(env)
    sid = ask(env).json()["id"]
    captions_remote.reset()
    captions_remote.sweep(env["conn"])
    assert gladia.deleted == [] and kept(env["conn"]) == [sid]
    ask(env, "session/end")  # known again from the database
    until(lambda: gladia.deleted == [sid])
    until(lambda: kept(env["conn"]) == [])


def test_a_session_nobody_ended_is_deleted_in_the_end(env, gladia):
    remote.save_live_key(KEY)
    choose(env)
    sid = ask(env).json()["id"]
    remote.save_live_key("")
    captions_remote.sweep(env["conn"], time.time() + captions_remote.MAX_S + 60)
    assert kept(env["conn"]) == [sid]  # no key for now: not forgotten
    remote.save_live_key(KEY)
    captions_remote.sweep(env["conn"], time.time() + captions_remote.MAX_S + 60)
    assert gladia.deleted == [sid] and kept(env["conn"]) == []


def test_leaving_the_remote_provider_ends_its_session(env, gladia):
    remote.save_live_key(KEY)
    choose(env)
    sid = ask(env).json()["id"]
    enable(env, False)
    until(lambda: gladia.deleted == [sid])


def test_without_its_key_the_mosque_falls_back_to_local(env, gladia):
    remote.save_live_key(KEY)
    choose(env)
    remote.save_live_key("")
    asked = client(env, headers={internal.HEADER: internal.local_token()}).get("/api/v1/internal/captions").json()
    assert asked["engine"] == "local"
