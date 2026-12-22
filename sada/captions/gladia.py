"""Speech recognition by Gladia's live API: same interface as `worker.LocalEars`, with this machine as a fallback.

A session is asked from the back office (which holds the key) at the first sound of a khutba, ended on pause and at
the end, and never lasts longer than allowed. When the provider refuses or falls silent, the captions go on with the
local model if the machine has it, else show nothing, while new attempts are made less and less often.
"""

from __future__ import annotations

import collections
import json
import logging
import queue
import threading
import time
from collections.abc import Callable

from .asr import Heard
from .draft import levels
from .segmenter import FRAME_MS

log = logging.getLogger("sada.captions")

BACKOFF_S = (2.0, 5.0, 15.0, 60.0, 300.0)
LONG_WAIT = {"no_key", "bad_key", "quota", "limit", "off"}  # trying again at once would not change the answer
RESUMES = 3
CHUNK_FRAMES = 4  # 120 ms of sound per message
TRANSLATION_WAIT_S = 3.0
END_WAIT_S = 3.0
MIN_CONFIDENCE = 0.3
MEMORY_S = 60.0  # of sound just sent, kept to know when it was captured and how loud it was
HOLE_S = 0.5  # two frames captured further apart than this were not said one after the other


class Sent:
    """The sound sent to one session. The provider counts the seconds it received: only this knows when they were
    captured, since what is said during a slow opening or a cut is late or never sent."""

    def __init__(self):
        self._lock = threading.Lock()
        self._frames: collections.deque[tuple[float, bytes]] = collections.deque(
            maxlen=round(MEMORY_S * 1000 / FRAME_MS)
        )
        self._count = 0

    def add(self, frames: list[tuple[float, bytes]]) -> None:
        with self._lock:
            self._frames += frames
            self._count += len(frames)

    def place(self, start: float, end: float) -> tuple[float, float, tuple[int, ...]] | None:
        """(capture times of `start` and `end`, loudness) of seconds of the provider's clock; None when forgotten."""
        with self._lock:
            first = self._count - len(self._frames)
            a = round(start * 1000 / FRAME_MS) - first
            b = round(end * 1000 / FRAME_MS) - first
            if a < 0 or a >= len(self._frames) or b <= a:
                return None
            said = [self._frames[n] for n in range(a, min(b, len(self._frames)))]
        whole = next((n for n in range(1, len(said)) if said[n][0] - said[n - 1][0] > HOLE_S), len(said))
        begun = said[0][0]
        over = max(said[-1][0], begun + (len(said) - 1) * FRAME_MS / 1000) + FRAME_MS / 1000  # a burst came late
        return begun, over, tuple(levels(b"".join(pcm for _at, pcm in said[:whole])))


class RemoteEars:
    dropped_late = 0

    def __init__(
        self,
        open_session: Callable[[], dict],
        close_session: Callable[[], None],
        translate: bool,
        max_lag_s: float,
        max_s: float,
        fallback: Callable[[], object | None] = lambda: None,
        connect=None,
        backoff: tuple[float, ...] = BACKOFF_S,
    ):
        self.open_session, self.close_session, self.translate = open_session, close_session, translate
        self.left_s, self.backoff = max_s, backoff
        self._fallback, self._local, self._built = fallback, None, False
        self._connect = connect or self._websocket
        self._frames: collections.deque[tuple[float, bytes]] = collections.deque(
            maxlen=round(max_lag_s * 1000 / FRAME_MS)
        )
        self._heard: queue.Queue = queue.Queue()
        self._waiting: collections.OrderedDict[str, list] = collections.OrderedDict()  # transcripts without French yet
        self._lock = threading.Lock()
        self._wanted, self._up, self._over = threading.Event(), threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="captions-remote")
        self._thread.start()

    # -- the interface of the worker

    @property
    def state(self) -> str:
        if self._up.is_set() or not self._built:
            return "remote" if self._up.is_set() else "starting"
        return "fallback" if self._local is not None else "unavailable"

    @property
    def dropped(self) -> int:
        return self.dropped_late + (self._local.dropped if self._local is not None else 0)

    def feed(self, frame: bytes) -> None:
        self._wanted.set()
        if len(self._frames) == self._frames.maxlen:
            self.dropped_late += 1  # the oldest sound leaves: never late
        self._frames.append((time.monotonic(), frame))
        if not self._up.is_set() and self._local is not None:
            self._local.feed(frame)

    def gap(self) -> None:
        self._frames.clear()
        if self._local is not None:
            self._local.gap()

    def pause(self) -> None:
        """The microphone is muted or the khutba is over: the session is ended, not kept open for nothing."""
        self._wanted.clear()
        self._frames.clear()
        if self._local is not None:
            self._local.pause()

    def next(self, timeout: float):
        self._release()
        try:
            return self._heard.get(timeout=0 if self._local is not None and not self._up.is_set() else timeout)
        except queue.Empty:
            pass
        return self._local.next(timeout) if self._local is not None and not self._up.is_set() else None

    def close(self) -> None:
        self.pause()
        self._over.set()
        self._thread.join(END_WAIT_S + 2)

    # -- the session

    @staticmethod
    def _websocket(url: str):
        from websockets.sync.client import connect

        return connect(url, open_timeout=10, close_timeout=2, max_size=1 << 20)

    def _run(self) -> None:
        failures = 0
        while not self._over.is_set():
            if not self._wanted.wait(0.2):
                continue
            began, code = time.monotonic(), "limit"
            if self.left_s > 0:
                try:
                    code = self._session(self.open_session())
                except Exception as e:  # noqa: BLE001 — whatever happened, the local model takes over
                    code = getattr(e, "code", "") or type(e).__name__
                finally:
                    self._up.clear()
                    self._end()
            if code == "paused":
                failures = 0
                continue
            log.warning("captions: remote transcription interrupted (%s)", code)
            self._fall_back()
            if time.monotonic() - began > 60:
                failures = 0
            wait = self.backoff[-1] if code in LONG_WAIT else self.backoff[min(failures, len(self.backoff) - 1)]
            failures += 1
            self._over.wait(wait)

    def _end(self) -> None:
        try:
            self.close_session()
        except Exception as e:  # noqa: BLE001
            log.info("captions: session not closed (%s)", type(e).__name__)

    def _fall_back(self) -> None:
        if not self._built:
            try:
                self._local = self._fallback()
            except Exception as e:  # noqa: BLE001
                log.warning("captions: no local recognition (%s)", type(e).__name__)
            self._built = True

    def _session(self, session: dict) -> str:
        """Runs one session to its end: "paused", or why it stopped. A socket that falls is taken up again."""
        until = time.monotonic() + min(self.left_s, float(session.get("max_s") or self.left_s))
        began, sent = time.monotonic(), Sent()
        try:
            for _attempt in range(RESUMES + 1):
                try:
                    with self._connect(session["url"]) as socket:
                        ending = self._talk(socket, until, sent)
                except Exception as e:  # noqa: BLE001 — refused or cut: the same address resumes the session
                    ending = "" if self._wanted.is_set() else "paused"
                    log.info("captions: connection lost (%s)", type(e).__name__)
                self._up.clear()
                if ending:
                    return ending
                self._fall_back()
                self._over.wait(self.backoff[0] / 2)
            return "lost"
        finally:
            self.left_s -= time.monotonic() - began

    def _talk(self, socket, until: float, sent: Sent) -> str:
        """Sends the sound until paused ("paused"), out of time ("limit") or cut ("")."""
        gone = threading.Event()

        def listen() -> None:
            try:
                for message in socket:
                    self._message(message, sent)
            except Exception:  # noqa: BLE001 — closed
                pass
            gone.set()

        listener = threading.Thread(target=listen, daemon=True, name="captions-listen")
        listener.start()
        if self._local is not None:  # what was said meanwhile was heard here: neither sent nor shown twice
            self._frames.clear()
            self._local.gap()
            self._local.pause()
        self._up.set()
        while self._wanted.is_set() and not self._over.is_set() and time.monotonic() < until:
            if gone.is_set():
                return ""
            if len(self._frames) < CHUNK_FRAMES:
                time.sleep(FRAME_MS / 1000)
                continue
            frames = [self._frames.popleft() for _n in range(CHUNK_FRAMES)]
            sent.add(frames)
            socket.send(b"".join(pcm for _at, pcm in frames))
        socket.send(json.dumps({"type": "stop_recording"}))
        gone.wait(END_WAIT_S)  # the last sentence
        return "limit" if self._wanted.is_set() and not self._over.is_set() else "paused"

    def _message(self, raw, sent: Sent) -> None:
        try:
            message = json.loads(raw)
            kind, data = message.get("type"), message.get("data") or {}
            if kind == "transcript" and data.get("is_final"):
                said = data["utterance"]
                start, end = float(said["start"]), float(said["end"])
                text, language = str(said["text"]).strip(), str(said.get("language") or "ar")
                if not text or float(said.get("confidence", 1.0)) < MIN_CONFIDENCE:
                    return
                now = time.monotonic()
                # sound forgotten since: about now, and no loudness, so that the draft does not use it
                start, end, loud = sent.place(start, end) or (now - (end - start), now, ())
                item = [now, Heard(text, language, levels=loud), start, end, None]
                with self._lock:
                    if self.translate and language != "fr":
                        self._waiting[str(data["id"])] = item
                    else:
                        self._heard.put(tuple(item))
            elif kind == "translation" and not message.get("error") and data.get("target_language") == "fr":
                with self._lock:
                    item = self._waiting.get(str(data["utterance_id"]))
                    if item is not None:
                        item[4] = str(data["translated_utterance"]["text"]).strip()
        except (AttributeError, KeyError, TypeError, ValueError):
            log.info("captions: unexpected message from the provider")
        self._release()

    def _release(self) -> None:
        """Hands over transcripts in order: with their translation, or without once it is late."""
        with self._lock:
            while self._waiting:
                key, item = next(iter(self._waiting.items()))
                if item[4] is None and time.monotonic() - item[0] < TRANSLATION_WAIT_S:
                    return
                del self._waiting[key]
                self._heard.put(tuple(item))
