"""Starts, pauses and stops the captions process for the orchestrator. Never in the way of the live.

`follow` is called from the engine's loop and only notes what is on air. Everything else (asking the back office,
starting a process, waiting for one to end) happens in this module's own thread, and any failure there is logged and
tried again later, less and less often.
"""

from __future__ import annotations

import collections
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from urllib.parse import urlencode

from ..i18n import _
from .draft import Draft

log = logging.getLogger("sada")

TICK_S = 1.0
ASK_S = 10.0
ASK_LIVE_S = 2.0  # while a khutba is on air or about to be: a Studio may take the work, or leave it
STUDIO_DELAY_S = 1.0  # about: from the Studio's microphone to the recording (the draft is then placed by its loudness)
BACKOFF_S = (5.0, 15.0, 60.0, 300.0)
FETCH_BACKOFF_S = (60.0, 300.0, 1800.0, 7200.0)  # downloads: gigabytes each time
STEADY_S = 120.0  # a process that lived this long starts again without waiting
LEAVE_S = 5.0
PLACES = 30  # the encoder tells its position late, never early: the earliest of these is the truest


def launch(config: dict, threads: int) -> subprocess.Popen:
    """The process, with its settings on its standard input: an address may hold a password, arguments are public."""
    env = {
        **os.environ,
        "OMP_NUM_THREADS": str(threads),
        "OPENBLAS_NUM_THREADS": str(threads),
        "VECLIB_MAXIMUM_THREADS": str(threads),
        "CT2_VERBOSE": "-1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    flags = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.Popen(
        [sys.executable, "-m", "sada.captions.worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        env=env,
        creationflags=flags,
        start_new_session=True,  # its own group: killed with whatever it started
    )
    tell(process, json.dumps(config))
    return process


def slay(process) -> None:
    """Ends a process that does not answer, with its children (ffmpeg, llama-server)."""
    if hasattr(os, "killpg"):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (OSError, TypeError):
            process.kill()
    else:
        process.kill()
    process.wait()


def tell(process, line: str) -> None:
    try:
        process.stdin.write((line + "\n").encode())
        process.stdin.flush()
    except (OSError, ValueError):
        pass  # already gone: seen at the next look


class Supervisor:
    def __init__(
        self,
        backoffice_url: str,
        api_port: int,
        camera_url: Callable[[], str],
        ask: Callable[[], dict] | None = None,
        start_process: Callable[[dict], subprocess.Popen] | None = None,
        models_ready: Callable[[], bool] | None = None,
        clock: Callable[[], float] = time.monotonic,
        draft: Callable[[], str] | None = None,
    ):
        self.url, self.port, self.camera_url, self.clock = backoffice_url, api_port, camera_url, clock
        self.draft = draft or (lambda: "")
        self._ask, self._start, self._ready = (
            ask or self._fetch,
            start_process or self._launch,
            models_ready or self._models,
        )
        self.active = self.muted = self.warm = self.live = False
        self.place: tuple[int, float] | None = None
        self._placed: tuple[int, float] | None = None
        self._begins: collections.deque[tuple[int, float]] = collections.deque(maxlen=PLACES)
        self.wanted: dict = {}
        self.process = None
        self.fetching = False  # the current process only downloads the models
        self._config: dict = {}
        self._said = (False, False, False)  # what the back office was last told
        self._after = 0  # last sentence of the Studio written in the draft
        self._book: Draft | None = None
        self._told = ""
        self._asked = self._started = self._next = float("-inf")
        self._next_fetch = float("-inf")
        self._failures = self._fetch_failures = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- the engine's side: no waiting, no I/O

    def follow(
        self,
        active: bool,
        muted: bool,
        warm: bool = False,
        position: tuple[int, float] | None = None,
        live: bool = False,
    ) -> None:
        """`active`: a khutba is on air. `warm`: one is about to be (the models are loaded meanwhile). `position`:
        the recording being written and the seconds already in it. `live`: anything is on air (nothing is downloaded)."""
        self.active, self.muted, self.warm, self.live = active, muted, warm, live or active
        if active and position is not None and position[1] > 0:
            recording = position[0]
            self._begins.append((recording, time.time() - position[1]))
            self.place = recording, min(began for r, began in tuple(self._begins) if r == recording)

    def start(self) -> None:
        if self.url and self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="sada-captions")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(LEAVE_S + 2)

    # -- this module's thread

    def _fetch(self) -> dict:
        from ..backoffice.internal import fetch_json, token

        url = self.url.rstrip("/") + "/api/v1/internal/captions?" + urlencode(
            {"port": self.port or 0, "air": int(self.active), "muted": int(self.muted), "warm": int(self.warm),
             "after": self._after}
        )  # fmt: skip
        return fetch_json(url, token())

    def _write(self, studio: dict) -> None:
        """What the Studio heard goes in the draft too, like what this machine hears."""
        lines, self._after = studio.get("lines") or [], int(studio.get("last") or 0)
        path = self.draft()
        if self._book is None or str(self._book.path or "") != path:
            self._book = Draft(path)
        if self.place is not None:
            self._book.place(*self.place)
        now = time.time() + STUDIO_DELAY_S
        for line in lines:
            start, end = now - float(line.pop("start_age_s")), now - float(line.pop("end_age_s"))
            self._book.write(start, end, line)

    def _launch(self, config: dict) -> subprocess.Popen:
        from .settings import load

        return launch(config, load().threads)

    def _models(self) -> bool:
        from . import models
        from .settings import load

        return models.files_ready(load(), bool(self.wanted.get("machine")))

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.look()
            except Exception as e:  # noqa: BLE001 — captions never cost the live anything
                log.warning(_("Live captions: {error}", error=type(e).__name__))
            self._stop.wait(TICK_S)
        self._end()

    def look(self) -> None:
        """One round: what is wanted, what runs, and the difference."""
        now = self.clock()
        says = (self.active, self.muted, self.warm)
        every = ASK_LIVE_S if (self.active or self.warm) and self.wanted.get("enabled") else ASK_S
        if now - self._asked >= every or says != self._said:
            self._asked, self._said = now, says
            try:
                self.wanted = self._ask() or {}
                if self.wanted.get("studio"):
                    self._write(self.wanted["studio"])
            except Exception as e:  # noqa: BLE001 — no answer: nothing changes
                log.debug("captions settings unreachable: %s", type(e).__name__)
        enabled = bool(self.wanted.get("enabled"))
        if self.process is not None and self.process.poll() is not None:
            self._ended(self.process.returncode, now)
        studio = self.wanted.get("studio") or {}
        # one computer at a time: the Studio that says it does the work replaces this machine; one that is only
        # getting ready keeps it from starting, but not from going on
        running = self.process is not None and not self.fetching
        elsewhere = bool(studio.get("working") or (studio.get("claims") and not running))
        needed = enabled and (self.active or self.warm) and not elsewhere
        quiet = not (self.active or self.warm or self.live)
        fetch = enabled and quiet and not elsewhere and not self._ready()
        config = {
            "camera_url": self.camera_url(),
            "backoffice_url": self.url,
            "api_port": self.port,
            "engine": self.wanted.get("engine") or "local",
            "translate": bool(self.wanted.get("translate")),
            "machine": bool(self.wanted.get("machine")),
            "fetch_only": fetch,
            "draft": self.draft(),
        }
        if self.process is not None and not self.fetching and (not needed or config != self._config):
            self._end()
        other = config["machine"] != self._config.get("machine")  # not the same files
        if self.process is not None and self.fetching and (other or not (enabled and quiet)):
            self._end()  # goes on from there after the live
        if self.process is None and (needed or fetch) and now >= (self._next_fetch if fetch else self._next):
            self.process, self._config, self.fetching = self._start(config), config, fetch
            self._started, self._told = now, ""
            self._placed = None
            if not fetch:
                log.info(_("Live captions: started"))
        if self.process is not None and not self.fetching:
            place, known = self.place, self._placed
            if place and (known is None or known[0] != place[0] or abs(known[1] - place[1]) > 0.1):
                tell(self.process, f"at {place[0]} {place[1]:.3f}")
                self._placed = place
            order = "run" if self.active and not self.muted else "pause"
            if order != self._told:
                tell(self.process, order)
                self._told = order

    def _ended(self, code: int, now: float) -> None:
        self._sweep()
        self.process = None
        if self.fetching:
            if self._ready():
                self._fetch_failures = 0
                return
            wait = FETCH_BACKOFF_S[min(self._fetch_failures, len(FETCH_BACKOFF_S) - 1)]
            self._fetch_failures += 1
            self._next_fetch = now + wait
            log.warning(_("Live captions: models not downloaded, new attempt in {seconds:.0f} s", seconds=wait))
            return
        if code == 0:
            self._failures, self._next = 0, now
            return
        if now - self._started >= STEADY_S:
            self._failures = 0
        wait = BACKOFF_S[min(self._failures, len(BACKOFF_S) - 1)]
        self._failures += 1
        self._next = now + wait
        log.warning(_("Live captions: stopped (code {code}), new attempt in {seconds:.0f} s", code=code, seconds=wait))

    def _sweep(self) -> None:
        """What a crashed process may have left behind it (its group outlives it)."""
        pid = getattr(self.process, "pid", None)
        if hasattr(os, "killpg") and isinstance(pid, int):
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass

    def _end(self) -> None:
        process, self.process = self.process, None
        if process is None:
            return
        try:
            process.stdin.close()  # the process ends with its input
        except OSError:
            pass
        try:
            process.wait(LEAVE_S)
        except subprocess.TimeoutExpired:
            slay(process)
        if not self.fetching:
            log.info(_("Live captions: stopped"))
