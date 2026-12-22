"""The one HTTP client: defaults (User-Agent, no redirect, size limit) and the error contract, against a local server."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest

from sada import httpclient
from sada.backoffice import internal
from sada.pipeline import llm


class _Handler(BaseHTTPRequestHandler):
    seen: list[dict] = []
    limited = 0

    def log_message(self, *a):  # silence
        pass

    def _reply(self, code: int, body: bytes = b"", headers: dict | None = None):
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _record(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        self.seen.append(
            {
                "method": self.command,
                "path": self.path,
                "ua": self.headers.get("User-Agent"),
                "token": self.headers.get(internal.HEADER),
                "body": raw,
            }
        )

    def do_GET(self):
        self._record()
        if self.path.startswith("/json"):
            self._reply(200, b'{"ok": true}', {"Content-Type": "application/json"})
        elif self.path.startswith("/empty"):
            self._reply(200)
        elif self.path.startswith("/big"):
            self._reply(200, b'{"x": "' + b"a" * 5000 + b'"}')
        elif self.path.startswith("/redirect"):
            self._reply(302, headers={"Location": "/json"})
        elif self.path.startswith("/text"):
            self._reply(200, "héllo".encode())
        elif self.path.startswith("/health"):
            self._reply(200, b"ok")
        else:
            self._reply(404, b"no")

    def do_POST(self):
        self._record()
        if self.path.startswith("/limited"):
            type(self).limited += 1
            if type(self).limited < 3:
                self._reply(429, headers={"Retry-After": "0"})
                return
            self._reply(200, b'{"choices": [1]}')
        elif self.path.startswith("/always429"):
            self._reply(429, headers={"Retry-After": "0"})
        else:
            self._reply(200, b'{"echo": true}')


@pytest.fixture
def server():
    _Handler.seen = []
    _Handler.limited = 0
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()
    srv.server_close()


def test_json_with_the_project_user_agent(server):
    assert httpclient.get_json(server + "/json") == {"ok": True}
    assert _Handler.seen[0]["ua"] == httpclient.USER_AGENT


def test_an_empty_answer_is_an_empty_object(server):
    assert httpclient.get_json(server + "/empty") == {}


def test_an_answer_over_the_limit_is_refused(server):
    with pytest.raises(httpclient.ResponseTooLarge):
        httpclient.get_json(server + "/big", limit=1024)
    assert httpclient.get_json(server + "/big", limit=1 << 20)["x"].startswith("aaa")


def test_an_error_status_raises(server):
    with pytest.raises(httpx.HTTPStatusError) as e:
        httpclient.get_json(server + "/missing")
    assert e.value.response.status_code == 404


def test_a_redirect_is_not_followed_unless_asked(server):
    with pytest.raises(httpx.HTTPStatusError):
        httpclient.get_json(server + "/redirect")
    assert httpclient.get_json(server + "/redirect", follow_redirects=True) == {"ok": True}


def test_unreachable_is_an_http_error():
    with pytest.raises(httpx.HTTPError):
        httpclient.get_json("http://127.0.0.1:9/", timeout=0.5)


def test_the_internal_token_goes_in_its_header(server):
    assert internal.fetch_json(server + "/json", "tok") == {"ok": True}
    assert internal.post_json(server + "/anything", "tok2", {"a": 1}) == {"echo": True}
    assert [s["token"] for s in _Handler.seen] == ["tok", "tok2"]
    assert json.loads(_Handler.seen[1]["body"]) == {"a": 1}


def test_send_json_raises_on_a_redirect_and_an_error(server):
    httpclient.send_json(server + "/anything", {"mosque": "x"}, headers={internal.HEADER: "t"})
    assert _Handler.seen[-1]["token"] == "t"
    with pytest.raises(httpx.HTTPStatusError):
        httpclient.send_json(server + "/always429", {})


def test_text_and_status_probe(server):
    assert httpclient.get_text(server + "/text") == "héllo"
    assert httpclient.is_up(server + "/health") is True
    assert httpclient.is_up(server + "/missing") is False
    assert httpclient.is_up("http://127.0.0.1:9/health", timeout=0.5) is False


def test_the_model_call_waits_out_a_rate_limit_then_answers(server, monkeypatch):
    waits = []
    # the module's own `time`: the real one is shared with the background threads of the other tests
    monkeypatch.setattr(llm, "time", SimpleNamespace(sleep=waits.append))
    assert llm._post(server + "/limited", {"q": 1}, {"Authorization": "Bearer k"}, 5) == {"choices": [1]}
    assert len(waits) == 2 and all(w >= 2.0 for w in waits)  # exponential backoff when Retry-After is 0
    assert _Handler.seen[-1]["ua"] == httpclient.USER_AGENT


def test_the_model_call_gives_up_after_its_retries(server, monkeypatch):
    monkeypatch.setattr(llm, "time", SimpleNamespace(sleep=lambda s: None))
    monkeypatch.setattr(llm, "RATE_LIMIT_RETRIES", 2)
    with pytest.raises(httpx.HTTPStatusError) as e:
        llm._post(server + "/always429", {}, {}, 5)
    assert e.value.response.status_code == 429
