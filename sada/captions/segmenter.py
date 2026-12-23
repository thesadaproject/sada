"""Cuts a live sound into utterances: speech between two pauses, never longer than the recogniser's window.

Fed with 30 ms frames of 16 kHz mono PCM as they arrive. An utterance ends on a short pause; a speaker who does not
pause is cut at the quietest moment of the last seconds, so a word is rarely split. Only the utterance being built is
kept, in memory.
"""

from __future__ import annotations

import collections
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

RATE = 16000
FRAME_MS = 30
FRAME_BYTES = RATE * FRAME_MS // 1000 * 2
_S = 1000 / FRAME_MS  # frames per second

MIN_S = 1.0  # shorter than this is a cough, a "amin", a chair
SHORT_S = 4.0  # until an utterance is this long, only a real pause ends it: a caption needs a few words
PAUSE_S = 0.45
LONG_PAUSE_S = 0.9
MAX_S = 11.0
CUT_WINDOW_S = 3.0  # where the quietest moment is looked for in an utterance that reached MAX_S
PREROLL_S = 0.3


@dataclass(frozen=True)
class Utterance:
    pcm: bytes  # s16le, 16 kHz, mono
    start: float  # seconds of sound since the segmenter started
    end: float

    @property
    def seconds(self) -> float:
        return self.end - self.start


def _default_vad() -> Callable[[bytes], bool]:
    import webrtcvad

    vad = webrtcvad.Vad(2)
    return lambda frame: vad.is_speech(frame, RATE)


class Segmenter:
    def __init__(self, is_speech: Callable[[bytes], bool] | None = None):
        self.is_speech = is_speech or _default_vad()
        self.n = 0  # frames seen
        self._pre: collections.deque[bytes] = collections.deque(maxlen=round(PREROLL_S * _S))
        self._recent: collections.deque[bool] = collections.deque(maxlen=10)
        self._frames: list[bytes] = []
        self._voiced = 0
        self._quiet = 0  # frames since the last voiced one

    def reset(self) -> None:
        """Forgets what was being said (muted microphone, sound lost); the clock goes on."""
        self._pre.clear()
        self._recent.clear()
        self._drop()

    def _drop(self) -> None:
        self._frames, self._voiced, self._quiet = [], 0, 0

    def feed(self, frame: bytes) -> Utterance | None:
        self.n += 1
        voice = self.is_speech(frame)
        self._recent.append(voice)
        if not self._frames:
            self._pre.append(frame)
            if sum(self._recent) >= 4:  # 120 ms of voice within 300 ms: speech, not a click
                self._frames = list(self._pre)
                self._voiced, self._quiet = sum(self._recent), 0
                self._pre.clear()
            return None
        self._frames.append(frame)
        if voice:
            self._voiced, self._quiet = self._voiced + 1, 0
        else:
            self._quiet += 1
        length = len(self._frames) / _S
        if self._quiet >= (PAUSE_S if length >= SHORT_S else LONG_PAUSE_S) * _S:
            return self._close(len(self._frames))
        if length >= MAX_S:
            return self._close(self._quietest())
        return None

    def _quietest(self) -> int:
        """Index after the quietest 150 ms of the last seconds."""
        first = len(self._frames) - round(CUT_WINDOW_S * _S)
        levels = np.array(
            [np.abs(np.frombuffer(f, np.int16).astype(np.float32)).mean() for f in self._frames[first:]],
            dtype=np.float32,
        )
        smooth = np.convolve(levels, np.ones(5) / 5, mode="valid")
        return first + int(smooth.argmin()) + 3

    def _close(self, cut: int) -> Utterance | None:
        frames, rest = self._frames[:cut], self._frames[cut:]
        end = self.n - len(rest)
        voiced = self._voiced
        self._drop()
        if rest:  # cut in the middle of the speech: what follows opens the next utterance
            self._frames, self._voiced = rest, len(rest)
        if voiced / _S < MIN_S * 0.6 or len(frames) / _S < MIN_S:
            return None
        return Utterance(b"".join(frames), (end - len(frames)) / _S, end / _S)
