"""Minimal Tear host protocol v4 server for Python model tests."""

from __future__ import annotations

import json
import os
import sys
import traceback
from typing import Any


class AssertionFail(Exception):
    def __init__(self, name: str, message: str, expected: Any = None, observed: Any = None):
        super().__init__(message)
        self.name = name
        self.message = message
        self.expected = expected
        self.observed = observed


def check_assert(cond: bool, name: str, message: str, expected: Any = None, observed: Any = None) -> None:
    if not cond:
        raise AssertionFail(name, message, expected=expected, observed=observed)


def _base_reply(req_id: int, ok: bool = True, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "v": 4,
        "id": req_id,
        "ok": ok,
        "idle": True,
        "out": [],
        "nextTimerNs": None,
        "timers": {},
        "events": [],
        "done": [],
        "decisions": {"platform": {"decisions": []}, "runtime": {"decisions": []}},
        "nodes": [],
        "commands": [],
    }
    out.update(extra)
    return out


def serve_tests(tests: dict[str, Any]) -> None:
    """Serve a mapping of test_id -> TestSpec over Tear v4 JSON-lines protocol.

    Each TestSpec implements:
      - info() -> dict (TestInfo)
      - open(seed: int, now_ns: int, bug: str | None) -> None
      - choices(now_ns: int) -> list[dict]
      - act(action: Any, now_ns: int) -> Any
      - check(now_ns: int) -> None
      - observe() -> Any
      - close() -> None
    """
    fds_env = os.environ.pop("TEAR_CHANNEL_FDS", None)
    if fds_env:
        r_fd, w_fd = (int(x) for x in fds_env.split(",", 1))
        reader = os.fdopen(r_fd, "r", encoding="utf-8", buffering=1)
        writer = os.fdopen(w_fd, "w", encoding="utf-8", buffering=1)
    else:
        reader = sys.stdin
        writer = sys.stdout

    current: Any = None

    def send(frame: dict[str, Any]) -> None:
        writer.write(json.dumps(frame, separators=(",", ":")) + "\n")
        writer.flush()

    for raw in reader:
        raw = raw.strip()
        if not raw:
            continue
        req = json.loads(raw)
        req_id = req["id"]
        op = req["op"]
        try:
            if op == "describe":
                send(_base_reply(req_id, result={"tests": [t.info() for t in tests.values()]}))
            elif op == "open":
                test_id = req.get("test") or next(iter(tests))
                current = tests[test_id]
                current.open(int(req["seed"]), int(req["nowNs"]), req.get("bug"))
                send(_base_reply(req_id, timers={h: None for h in current.info()["hosts"]}))
            elif op == "choices":
                chs = current.choices(int(req["nowNs"]))
                send(_base_reply(req_id, result={"choices": chs}))
            elif op == "act":
                res = current.act(req["action"], int(req["nowNs"]))
                send(_base_reply(req_id, result=res))
            elif op == "reply":
                send(_base_reply(req_id))
            elif op == "check":
                current.check(int(req["nowNs"]))
                send(_base_reply(req_id))
            elif op == "settle":
                snap = current.observe()
                send(_base_reply(req_id, result=snap))
            elif op == "turn":
                send(_base_reply(req_id))
            elif op == "close":
                if current is not None:
                    current.close()
                    current = None
                send(_base_reply(req_id))
            else:
                send(
                    _base_reply(
                        req_id,
                        ok=False,
                        error={"kind": "protocol", "message": f"unsupported op: {op}"},
                    )
                )
        except AssertionFail as e:
            failure: dict[str, Any] = {"name": e.name, "message": e.message}
            if e.expected is not None:
                failure["expected"] = e.expected
            if e.observed is not None:
                failure["observed"] = e.observed
            send(
                _base_reply(
                    req_id,
                    ok=False,
                    error={"kind": "assert", "message": e.message, "failure": failure},
                )
            )
        except Exception as e:
            send(
                _base_reply(
                    req_id,
                    ok=False,
                    error={"kind": "defect", "message": str(e), "stack": traceback.format_exc()},
                )
            )
