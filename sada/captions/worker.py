"""The captions process: reads the live's sound, writes French text to the back office. No sound is kept; the words
are, beside the recording they belong to (`draft.py`).

Started by `supervisor.py` with one JSON line on its standard input, then commands, one per line: `run`, `pause`,
`at <recording> <clock time of its position 0>`.
The end of the input ends the process, so it never outlives the orchestrator. It lowers its own priority: the
encoder of the live always comes first. Its log never holds a word of what was said.
"""

from __future__ import annotations

import collections
import dataclasses
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlencode

from .. import source
from ..pipeline import binaries
from ..pipeline.quran import load_verses
from . import models
from .draft import Draft, levels
from .meaning import Caption, Meaning, Quran
from .segmenter import FRAME_BYTES, FRAME_MS, RATE, Segmenter, Utterance
from .settings import FRENCH_MODEL, LANGUAGE_MODEL, Settings, load

log = logging.getLogger("sada.captions")
STATUS_S = 10.0
RETRY_S = 2.0


def be_modest() -> None:
    """Lowest priority that still runs, and first in line if the memory runs out (Linux)."""
    try:
        if hasattr(os, "nice"):
            os.nice(10)
        Path("/proc/self/oom_score_adj").write_text("900")
    except OSError:
        pass


class Backlog:
    """Utterances waiting for the recogniser. Speech that waited too long is dropped, never shown late."""

    def __init__(self, max_lag_s: float, clock=time.monotonic):
        self.max_lag_s, self.clock = max_lag_s, clock
        self.dropped = 0
        self._waiting: collections.deque[tuple[float, Utterance]] = collections.deque()
        self._ready = threading.Condition()

    def put(self, utterance: Utterance) -> None:
        with self._ready:
            self._waiting.append((self.clock(), utterance))
            self._prune()
            self._ready.notify()

    def _prune(self) -> None:
        while self._waiting and self.clock() - self._waiting[0][0] > self.max_lag_s:
            self._waiting.popleft()
            self.dropped += 1

    def get(self, timeout: float) -> tuple[float, Utterance] | None:
        """(when it was finished, utterance) or None."""
        with self._ready:
            if not self._waiting:
                self._ready.wait(timeout)
            self._prune()
            return self._waiting.popleft() if self._waiting else None

    def clear(self) -> None:
        with self._ready:
            self._waiting.clear()


class Sound(threading.Thread):
    """Reads the live's sound with ffmpeg and gives 30 ms frames to `sink` while it is on."""

    def __init__(self, url: str, sink, on_gap):
        super().__init__(daemon=True, name="captions-sound")
        self.url, self.sink, self.on_gap = url, sink, on_gap
        self.on = threading.Event()
        self.proc: subprocess.Popen | None = None

    def run(self) -> None:
        while True:
            self.on.wait()
            command = [
                binaries.find_ffmpeg(), "-hide_banner", "-nostdin", "-loglevel", "quiet",
                *source.input_options(self.url), "-i", self.url,
                "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-",
            ]  # fmt: skip
            try:
                self.proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
                assert self.proc.stdout is not None
                while self.on.is_set() and len(frame := self.proc.stdout.read(FRAME_BYTES)) == FRAME_BYTES:
                    self.sink(frame)
            except OSError as e:
                log.warning("captions: the sound cannot be read (%s)", type(e).__name__)
            finally:
                self.close()
            self.on_gap()
            time.sleep(RETRY_S if self.on.is_set() else 0)

    def close(self) -> None:
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait()
            self.proc = None


class Publisher:
    """Sends captions and state to the back office. A caption that cannot be sent at once is lost, not queued."""

    def __init__(self, backoffice_url: str, api_port: int, post=None):
        from ..backoffice.internal import post_json, token

        self.url = backoffice_url.rstrip("/") + "/api/v1/internal/captions?" + urlencode({"port": api_port or 0})
        self.post = post or (lambda body: post_json(self.url, token(), body))
        self.run, self.n = uuid.uuid4().hex, 0
        self.refused = False  # the back office answered that captions are off (or that this is a rehearsal)
        self._lock = threading.Lock()
        self._said = 0.0

    def send(self, state: str, captions: list[Caption] = (), force: bool = False) -> bool:
        with self._lock:
            if not captions and not force and time.monotonic() - self._said < STATUS_S:
                return True
            self._said, self.n = time.monotonic(), self.n + 1
            segments = [{"text": c.text, "kind": c.kind, "ref": c.ref} for c in captions]
            try:
                self.post({"run": self.run, "n": self.n, "state": state, "segments": segments[-8:]})
                self.refused = False
                return True
            except Exception as e:  # noqa: BLE001 — the back office being away never stops the captions
                self.refused = getattr(getattr(e, "response", None), "status_code", 0) == 409
                log.info("captions: not sent (%s)", type(e).__name__)
                return False


class LocalEars:
    """Speech recognition on this machine."""

    state = "local"

    def __init__(self, recogniser, max_lag_s: float, segmenter: Segmenter | None = None):
        self.recogniser, self.backlog = recogniser, Backlog(max_lag_s)
        self.segmenter = segmenter or Segmenter()

    def feed(self, frame: bytes) -> None:
        if (utterance := self.segmenter.feed(frame)) is not None:
            # from the segmenter's own time, which stops with the sound, to the monotonic clock
            shift = time.monotonic() - self.segmenter.n * FRAME_MS / 1000
            self.backlog.put(Utterance(utterance.pcm, utterance.start + shift, utterance.end + shift))

    def gap(self) -> None:
        self.segmenter.reset()

    def pause(self) -> None:
        self.backlog.clear()

    def next(self, timeout: float):
        """(finished at, transcript, start, end, translation or None), or None when nothing was said."""
        item = self.backlog.get(timeout)
        if item is None:
            return None
        at, utterance = item
        heard = self.recogniser.recognise(utterance)
        if heard is None:
            return None
        return at, dataclasses.replace(heard, levels=tuple(levels(utterance.pcm))), utterance.start, utterance.end, None

    @property
    def dropped(self) -> int:
        return self.backlog.dropped


class Stats:
    """Numbers only, for the log: how late the captions are and what they cost."""

    def __init__(self):
        self.since, self.count, self.shown, self.delays = time.monotonic(), 0, 0, []

    def add(self, at: float, shown: int) -> None:
        self.count += 1
        self.shown += shown
        if shown:
            self.delays.append(time.monotonic() - at)

    def line(self, dropped: int) -> str:
        used = time.process_time()
        spent = max(1e-6, time.monotonic() - self.since)
        delays = sorted(self.delays) or [0.0]
        out = (
            f"utterances={self.count} captions={self.shown} dropped={dropped} "
            f"delay_median={delays[len(delays) // 2]:.1f}s delay_max={delays[-1]:.1f}s cpu={used / spent:.0%}"
        )
        try:
            import resource

            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            return f"{out} peak_ram={peak / (1e6 if sys.platform == 'darwin' else 1e3):.0f}MB"
        except ImportError:  # Windows
            return out


def build_local(settings: Settings) -> LocalEars:
    from .asr import ArabicRecogniser, BilingualRecogniser, WhisperRecogniser

    where = models.asr_folder(settings)
    if models.is_whisper(where):
        recogniser = WhisperRecogniser(where, settings.threads)
    else:
        recogniser = ArabicRecogniser(where, settings.threads)
        if models.french_ready(settings):
            recogniser = BilingualRecogniser(
                recogniser,
                WhisperRecogniser(models.folder(settings, LANGUAGE_MODEL[0]), settings.threads),
                lambda: WhisperRecogniser(models.folder(settings, FRENCH_MODEL[0]), settings.threads),
            )
    return LocalEars(recogniser, settings.max_lag_s)


def build_translator(settings: Settings):
    """The translation model, or None when this machine cannot run it."""
    from .translate import LocalTranslator

    server = models.llama_server(settings)
    if server is None or not models.mt_path(settings).is_file():
        log.warning("captions: no translation model, only verses and formulas are shown")
        return None
    return LocalTranslator(server, models.mt_path(settings), settings.threads)


class NoSession(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def build_remote(settings: Settings, publisher: Publisher, translate: bool):
    import httpx

    from ..backoffice.internal import HEADER, token
    from .gladia import RemoteEars

    def ask(path: str) -> dict:
        address = publisher.url.replace("/internal/captions?", f"/internal/captions/{path}?")
        answer = httpx.post(address, headers={HEADER: token()}, timeout=20.0)
        if answer.status_code == 200:
            return answer.json()
        try:
            code = str(answer.json().get("code") or "")
        except ValueError:
            code = ""
        raise NoSession(code or f"http_{answer.status_code}")

    return RemoteEars(
        open_session=lambda: ask("session"),
        close_session=lambda: ask("session/end"),
        translate=translate,
        max_lag_s=settings.max_lag_s,
        max_s=settings.remote_max_s,
        fallback=lambda: build_local(settings) if models.asr_ready(settings) else None,
    )


class Worker:
    def __init__(
        self,
        ears,
        meaning: Meaning,
        publisher: Publisher,
        url: str,
        draft: Draft | None = None,
        translates: Callable[[str], bool] = lambda _state: True,
    ):
        """`translates(state)`: whether sentences are translated when the ears are in that state."""
        self.translates = translates
        self.ears, self.meaning, self.publisher = ears, meaning, publisher
        self.running, self.over = threading.Event(), threading.Event()
        self.sound = Sound(url, self._frame, ears.gap)
        self.stats = Stats()
        self.draft = draft or Draft(None)

    def _frame(self, frame: bytes) -> None:
        if self.running.is_set():
            self.ears.feed(frame)

    def command(self, line: str) -> None:
        if line == "run":
            self.running.set()
            self.sound.on.set()
        elif line == "pause":
            self.running.clear()
            self.sound.on.clear()
            self.ears.gap()
            self.ears.pause()
        elif line.startswith("at "):
            _at, recording, began = line.split()
            self.draft.place(int(recording), float(began))

    def step(self, timeout: float = 0.5) -> None:
        item = self.ears.next(timeout)
        captions: list[Caption] = []
        kept = None
        if item is not None and self.running.is_set():  # a microphone muted meanwhile: what was heard is dropped
            at, heard, start, end, french = item
            captions = self.meaning.read(heard, start, end, french)
            self.stats.add(at, len(captions))
            kept = (
                heard,
                start,
                end,
                captions,
                self.meaning.doubt or not heard.sure,
                "gladia" if self.ears.state == "remote" else "local",
            )
        state = self.ears.state
        if state in ("local", "remote", "fallback") and not self.translates(state):
            state = "untranslated"  # only verses and known formulas come out
        self.publisher.send(state, captions if self.running.is_set() else [], force=kept is not None)
        if kept and not self.publisher.refused:  # turned off meanwhile: nothing more is written
            self.draft.add(*kept)

    def loop(self) -> None:
        self.sound.start()
        while not self.over.is_set():
            self.step()

    def close(self) -> None:
        self.over.set()
        self.sound.on.clear()
        self.sound.close()
        self.ears.pause()


def _wait_without_models(publisher: Publisher) -> None:
    """A khutba is on air and the recognition model is not here: it is not fetched now, the live needs the network. The
    console is told, until the orchestrator closes this process."""
    over = threading.Event()

    def listen() -> None:
        for _line in sys.stdin:
            pass
        over.set()

    threading.Thread(target=listen, daemon=True, name="captions-commands").start()
    while not over.is_set():
        publisher.send("unavailable")
        over.wait(1.0)


def _commands(worker: Worker) -> None:
    for line in sys.stdin:
        worker.command(line.strip())
    worker.over.set()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    be_modest()
    for name in ("SIGTERM", "SIGHUP"):  # ends like the rest, closing what it started
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_args: sys.exit(0))
    config = json.loads(sys.stdin.readline() or "{}")
    settings = load()
    remote = config.get("engine") == "gladia"
    publisher = Publisher(config["backoffice_url"], config.get("api_port") or 0)
    if config.get("fetch_only"):  # the only time anything is downloaded: never during a live
        publisher.send("downloading", force=True)
        models.fetch(settings, bool(config.get("machine")))
        return 0
    if not remote and not models.asr_ready(settings):
        log.warning("captions: the recognition model is not here, nothing is shown")
        _wait_without_models(publisher)
        publisher.send("off", force=True)
        return 0
    publisher.send("starting", force=True)
    machine = bool(config.get("machine"))  # the mosque accepts automatic translation, not only the sure texts
    translator = build_translator(settings) if machine else None
    meaning = Meaning(Quran(load_verses(), settings.threads), translator or (lambda _text: ""), machine)
    remote_french = machine and remote and bool(config.get("translate"))

    def translates(state: str) -> bool:
        return not machine or translator is not None or (remote_french and state == "remote")

    ears = build_remote(settings, publisher, remote_french) if remote else build_local(settings)
    worker = Worker(ears, meaning, publisher, config["camera_url"], Draft(config.get("draft")), translates)
    threading.Thread(target=_commands, args=(worker,), daemon=True, name="captions-commands").start()
    log.info("captions: ready")
    try:
        worker.loop()
    finally:
        worker.close()
        if hasattr(ears, "close"):
            ears.close()
        if hasattr(translator, "close"):
            translator.close()
        publisher.send("off", force=True)
        log.info("captions: %s", worker.stats.line(worker.ears.dropped))
    return 0


if __name__ == "__main__":
    sys.exit(main())
