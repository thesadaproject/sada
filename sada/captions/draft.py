"""What was heard during the live, kept beside the run's sessions.json as a first draft for the pipeline.

One JSON line per utterance, placed on the recording being written at that moment (`recording`, `start`, `end`: the
same positions as in sessions.json). It holds words, so it lives in the run's folder and leaves with it, and nothing of
it goes to a log. The engine only knows when a sound was heard, to a second or so: `levels`, the loudness of the
utterance, lets the pipeline (`pipeline/live_draft.py`) find its exact place in the recording.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import numpy as np

from .asr import Heard
from .segmenter import RATE

log = logging.getLogger("sada.captions")
FILE = "captions.jsonl"
LEVEL_S = 0.05
KEEP_PLACES = 8


def levels(pcm: bytes) -> list[int]:
    """Loudness in dB, one value per `LEVEL_S`."""
    size = round(LEVEL_S * RATE)
    samples = np.frombuffer(pcm, np.int16).astype(np.float32)
    samples = samples[: len(samples) // size * size].reshape(-1, size)
    return [int(v) for v in np.round(20 * np.log10(np.sqrt((samples**2).mean(axis=1)) + 1))]


def said(heard: Heard, captions, doubt: bool, engine: str) -> dict:
    """What is kept of an utterance, but its place."""
    return {
        "language": heard.language,
        "text": heard.text,
        "words": [[w, round(s, 2), round(e, 2)] for w, s, e in heard.words],  # from the start of the utterance
        "captions": [{"text": c.text, "kind": c.kind, "ref": c.ref} for c in captions],
        "engine": engine,
        "model": heard.model,
        "confidence": round(heard.logprob, 3) if heard.logprob else None,
        "doubt": doubt,  # resembles the Quran without being recognised, or hardly sounds like Arabic
        "levels": list(heard.levels),
    }


class Draft:
    """Appends utterances. A disk that refuses a line costs that line, never a caption."""

    def __init__(self, path: str | None, clock=time.time, monotonic=time.monotonic):
        self.path, self.clock, self.monotonic = Path(path) if path else None, clock, monotonic
        self._places: list[tuple[int, float]] = []  # (recording, clock time of its first second)
        self._failed = False

    def place(self, recording: int, began: float) -> None:
        """Recording `recording` is being written; its position 0 was at `began` on the clock."""
        if self._places and self._places[-1][0] == recording:
            self._places[-1] = (recording, began)
        else:
            self._places = [*self._places, (recording, began)][-KEEP_PLACES:]

    def add(self, heard: Heard, start: float, end: float, captions, doubt: bool, engine: str) -> None:
        """`start`, `end`: on the monotonic clock."""
        shift = self.clock() - self.monotonic()
        self.write(start + shift, end + shift, said(heard, captions, doubt, engine))

    def write(self, start: float, end: float, words: dict) -> None:
        """`start`, `end`: on the clock; `words`: see `said`."""
        if self.path is None:
            return
        place = next((p for p in reversed(self._places) if p[1] <= start + 0.5), None)
        if place is None:
            return
        line = {
            "recording": place[0],
            "start": round(max(0.0, start - place[1]), 2),
            "end": round(end - place[1], 2),
            **words,
        }
        try:
            data = (json.dumps(line, ensure_ascii=False) + "\n").encode()
            with open(self.path, "ab") as f:
                if f.tell() and self._failed:
                    f.write(b"\n")  # ends a line that may have been cut short
                f.write(data)
            self._failed = False
        except OSError as e:
            if not self._failed:
                log.warning("captions: the draft cannot be written (%s)", type(e).__name__)
            self._failed = True
