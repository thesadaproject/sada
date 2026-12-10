"""Minimal Tear host protocol v4 server for Python model tests."""

from __future__ import annotations

import json
import os
import sys
import traceback
from typing import Any


class AssertFailure(Exception):
    def __init__(self, name: str, message: str, expected: Any = None, observed: Any = None):
        super().__init__(message)
        self.name = name
        self.message = message
        self.expected = expected
        self.observed = observed


class TearTest:
    id: str = "test"
    description: str = ""
    max_steps: int = 20
    concurrency: int | None = None

    def open(self, seed: int, data_dir: str, bug: str | None = None) -> None:
        raise NotImplementedError

    def choices(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def act(self, action: Any) -> Any:
        raise NotImplementedError

    def snapshot(self) -> Any:
        return {}

    def check(self) -> None:
        pass

    def close(self) -> None:
        pass


def _base_reply(req_id: int, ok: bool = True) -> dict[str, Any]:
    return {
        "v": 4,
        "id": req_id,
        "ok": ok,
        "idle": True,
        "out": [],
        "nextTimerNs": None,
        "timers": {"app": None},
        "events": [],
        "done": [],
        "decisions": {"platform": {"decisions": []}, "runtime": {"decisions": []}},
        "nodes": [],
        "commands": [],
    }


def _assert_reply(req_id: int, err: AssertFailure) -> dict[str, Any]:
    rep = _base_reply(req_id, ok=False)
    failure: dict[str, Any] = {"name": err.name, "message": err.message}
    if err.expected is not None:
        failure["expected"] = err.expected
    if err.observed is not None:
        failure["observed"] = err.observed
    rep["error"] = {
        "kind": "assert",
        "message": err.message,
        "failure": failure,
    }
    return rep


def _defect_reply(req_id: int, exc: BaseException) -> dict[str, Any]:
    rep = _base_reply(req_id, ok=False)
    rep["error"] = {
        "kind": "defect",
        "message": f"{type(exc).__name__}: {exc}",
        "stack": traceback.format_exc(),
    }
    return rep


def serve_tests(tests: list[TearTest]) -> None:
    fds_env = os.environ.pop("TEAR_CHANNEL_FDS", None)
    if fds_env:
        r_fd, w_fd = (int(x) for x in fds_env.split(",", 1))
        in_stream = os.fdopen(r_fd, "r", encoding="utf-8", buffering=1)
        out_stream = os.fdopen(w_fd, "w", encoding="utf-8", buffering=1)
    else:
        in_stream = sys.stdin
        out_stream = sys.stdout

    by_id = {t.id: t for t in tests}
    current: TearTest | None = None

    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        req = json.loads(line)
        req_id = req["id"]
        op = req["op"]
        try:
            if op == "describe":
                rep = _base_reply(req_id)
                test_infos = []
                for t in tests:
                    info: dict[str, Any] = {
                        "id": t.id,
                        "description": t.description,
                        "maxSteps": t.max_steps,
                        "hosts": ["app"],
                    }
                    if t.concurrency and t.concurrency >= 2:
                        info["concurrency"] = t.concurrency
                    test_infos.append(info)
                rep["result"] = {"tests": test_infos}
            elif op == "open":
                if current is not None:
                    current.close()
                test_id = req.get("test") or tests[0].id
                current = by_id[test_id]
                current.open(int(req["seed"]), req.get("dataDir") or "", req.get("bug"))
                rep = _base_reply(req_id)
            elif op == "choices":
                assert current is not None
                rep = _base_reply(req_id)
                rep["result"] = {"choices": current.choices()}
            elif op == "act":
                assert current is not None
                res = current.act(req["action"])
                rep = _base_reply(req_id)
                rep["result"] = res
            elif op == "settle":
                assert current is not None
                rep = _base_reply(req_id)
                rep["result"] = current.snapshot()
            elif op == "check":
                assert current is not None
                current.check()
                rep = _base_reply(req_id)
            elif op == "reply":
                rep = _base_reply(req_id)
            elif op == "close":
                if current is not None:
                    current.close()
                    current = None
                rep = _base_reply(req_id)
            else:
                rep = _base_reply(req_id)
        except AssertFailure as e:
            rep = _assert_reply(req_id, e)
        except BaseException as e:  # noqa: BLE001
            rep = _defect_reply(req_id, e)

        out_stream.write(json.dumps(rep, ensure_ascii=False) + "\n")
        out_stream.flush()
