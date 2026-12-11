"""Minimal Tear v4 JSON-lines host protocol server for Python model tests."""

from __future__ import annotations

import json
import os
import sys
import traceback
from collections.abc import Callable
from typing import Any


class TearAssertError(AssertionError):
    def __init__(self, name: str, message: str, expected: Any = None, observed: Any = None):
        super().__init__(message)
        self.name = name
        self.message = message
        self.expected = expected
        self.observed = observed


def _reply_envelope(
    req_id: int,
    ok: bool,
    *,
    result: Any = None,
    error: dict | None = None,
    timers: dict[str, str | None] | None = None,
    state: Any = None,
) -> dict:
    frame: dict[str, Any] = {
        "v": 4,
        "id": req_id,
        "ok": ok,
        "idle": True,
        "out": [],
        "nextTimerNs": None,
        "timers": timers if timers is not None else {},
        "events": [],
        "done": [],
        "decisions": {"platform": {"decisions": []}, "runtime": {"decisions": []}},
        "nodes": [],
        "commands": [],
    }
    if ok and result is not None:
        frame["result"] = result
    if not ok and error is not None:
        frame["error"] = error
    if state is not None:
        frame["state"] = state
    return frame


def serve(tests: dict[str, Callable[[], Any]]) -> None:
    """Serve a dict of {test_id: factory} over Tear v4 JSON-lines protocol.

    Each test instance returned by `factory()` implements:
      - info() -> dict (TestInfo)
      - open(seed: int, bug: str | None) -> None
      - choices() -> list[dict]
      - act(action: dict) -> Any
      - check() -> None  (raise TearAssertError on invariant violation)
      - snapshot() -> dict
      - close() -> None
    """
    fds = os.environ.pop("TEAR_CHANNEL_FDS", None)
    if fds:
        rfd, wfd = (int(x) for x in fds.split(",")[0:2])
        inp = os.fdopen(rfd, "r", encoding="utf-8")
        out = os.fdopen(wfd, "w", encoding="utf-8", buffering=1)
    else:
        inp = sys.stdin
        out = sys.stdout

    instances = {tid: factory() for tid, factory in tests.items()}
    active = None
    active_nodes: list[str] = []

    def send(frame: dict) -> None:
        out.write(json.dumps(frame, separators=(",", ":")) + "\n")
        out.flush()

    for raw in inp:
        line = raw.strip()
        if not line:
            continue
        req = json.loads(line)
        req_id = req["id"]
        op = req["op"]
        timers = {n: None for n in active_nodes} if active is not None else {}
        try:
            if op == "describe":
                infos = [inst.info() for inst in instances.values()]
                send(_reply_envelope(req_id, True, result={"tests": infos}, timers={}))
            elif op == "open":
                tid = req.get("test") or next(iter(instances))
                active = instances[tid]
                active_nodes = list(req.get("nodes") or active.info()["hosts"])
                active.open(int(req["seed"]), req.get("bug"))
                send(_reply_envelope(req_id, True, timers={n: None for n in active_nodes}))
            elif op == "choices":
                assert active is not None
                send(_reply_envelope(req_id, True, result={"choices": active.choices()}, timers=timers))
            elif op == "act":
                assert active is not None
                res = active.act(req["action"])
                send(_reply_envelope(req_id, True, result=res, timers=timers, state=active.snapshot()))
            elif op in ("reply", "turn", "evict"):
                send(_reply_envelope(req_id, True, timers=timers))
            elif op == "check":
                assert active is not None
                active.check()
                send(_reply_envelope(req_id, True, timers=timers, state=active.snapshot()))
            elif op == "settle":
                assert active is not None
                send(_reply_envelope(req_id, True, result=active.snapshot(), timers=timers))
            elif op == "close":
                if active is not None:
                    active.close()
                    active = None
                    active_nodes = []
                send(_reply_envelope(req_id, True, timers={}))
            else:
                send(
                    _reply_envelope(
                        req_id,
                        False,
                        error={"kind": "protocol", "message": f"unsupported op: {op}"},
                        timers=timers,
                    )
                )
        except TearAssertError as err:
            failure: dict[str, Any] = {"name": err.name, "message": err.message}
            if err.expected is not None:
                failure["expected"] = err.expected
            if err.observed is not None:
                failure["observed"] = err.observed
            send(
                _reply_envelope(
                    req_id,
                    False,
                    error={
                        "kind": "assert",
                        "message": err.message,
                        "stack": traceback.format_exc(),
                        "failure": failure,
                    },
                    timers=timers,
                    state=active.snapshot() if active is not None else None,
                )
            )
        except Exception as err:
            send(
                _reply_envelope(
                    req_id,
                    False,
                    error={
                        "kind": "defect",
                        "message": f"{type(err).__name__}: {err}",
                        "stack": traceback.format_exc(),
                    },
                    timers=timers,
                    state=active.snapshot() if active is not None else None,
                )
            )
