"""Live captions whose heavy work is done by the publishing Sada Studio (docs/live-captions.md).

The Studio listens and runs the models. What may be shown is decided here, by the same rules as everywhere
(`captions/meaning.py`): it sends what it heard, gets back the sentences to translate, and sends their French. Kept in
memory only, for the mosque's screens and until its orchestrator has fetched the words for the transcript. The
orchestrator learns here who does the work: one computer at a time.
"""

from __future__ import annotations

import collections
import json
import logging
import math
import re
import threading
import time
import uuid
from dataclasses import dataclass, field

from ..captions import draft
from ..captions.asr import Heard
from ..captions.meaning import Caption, Meaning, Pending, Quran
from ..captions.translate import prompt, tidy
from . import captions_live

log = logging.getLogger("sada")

STATES = ("starting", "downloading", "local", "paused", "slow", "off")
WORKING = ("local", "paused")
SILENCE_S = 10.0  # a Studio that says nothing for this long has gone
STARTING_S = 90.0  # how long it may keep the work while it gets ready
HOLD_S = 60.0  # after it gave up in the middle of a khutba, before it may take the work again
ENGINE_TTL_S = 30.0  # the orchestrator says every few seconds whether a khutba is on air
MAX_AGE_S = 15.0  # a sentence said longer ago is not shown any more
TRANSLATION_S = 8.0  # how long the following sentences wait for a translation
KEPT_LINES = 200
OTHER_S = 15.0  # another computer captioned this live less long ago: what it heard is not shown twice

MAX_BODY = 128 * 1024
MAX_HEARD = 4
MAX_TRANSLATED = 12
MAX_TEXT = 1000
MAX_FRENCH = 2000
MAX_WORDS = 200
MAX_LEVELS = 700  # 35 s
MAX_UTTERANCE_MS = 30_000
_RUN = re.compile(r"^[a-f0-9]{8,32}$")


# ------------------------------------------------------------------ what a Studio may send


def _number(v, low: float, high: float) -> bool:
    return not isinstance(v, bool) and isinstance(v, int | float) and math.isfinite(v) and low <= v <= high


def _int(v, low: int, high: int) -> bool:
    return type(v) is int and low <= v <= high


def _heard(item) -> dict | None:
    if not isinstance(item, dict):
        return None
    text, words, levels = item.get("text"), item.get("words") or [], item.get("levels") or []
    model, confidence = item.get("model") or "", item.get("confidence")
    good = (
        _int(item.get("id"), 0, 2**31)
        and isinstance(text, str)
        and 0 < len(text.strip()) <= MAX_TEXT
        and item.get("lang") in ("ar", "fr")
        and isinstance(item.get("sure"), bool)
        and _int(item.get("age_ms"), 0, 10 * 60_000)
        and _int(item.get("duration_ms"), 1, MAX_UTTERANCE_MS)
        and isinstance(model, str)
        and len(model) <= 200
        and (confidence is None or _number(confidence, -100, 1))
        and isinstance(levels, list)
        and len(levels) <= MAX_LEVELS
        and all(_int(v, 0, 100) for v in levels)
        and isinstance(words, list)
        and len(words) <= MAX_WORDS
        and all(
            isinstance(w, list)
            and len(w) == 3
            and isinstance(w[0], str)
            and 0 < len(w[0]) <= 60
            and _number(w[1], 0, 60)
            and _number(w[2], w[1], 60)
            for w in words
        )
    )
    if not good:
        return None
    return {**item, "text": " ".join(text.split()), "words": words, "levels": levels, "model": model}


def parse(raw: bytes) -> dict | None:
    """The body of a report, or None when anything in it is not as agreed."""
    if len(raw) > MAX_BODY:
        return None
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    run, heard, translated = body.get("run"), body.get("heard", []), body.get("translated", [])
    if not (isinstance(run, str) and _RUN.match(run) and _int(body.get("n"), 1, 2**31)):
        return None
    if body.get("state") not in STATES or not isinstance(heard, list) or not isinstance(translated, list):
        return None
    if len(heard) > MAX_HEARD or len(translated) > MAX_TRANSLATED:
        return None
    heard = [_heard(item) for item in heard]
    if None in heard or not all(
        isinstance(t, dict)
        and _int(t.get("id"), 0, 2**31)
        and isinstance(t.get("text"), str)
        and len(t["text"]) <= MAX_FRENCH
        for t in translated
    ):
        return None
    return {"run": run, "n": body["n"], "state": body["state"], "heard": heard, "translated": translated}


# ------------------------------------------------------------------ one mosque


@dataclass
class _Sentence:
    until: float  # not waited for any longer, then
    parts: list  # Caption | (number asked, Pending) | None, in reading order
    ended: float
    seconds: float
    heard: Heard
    doubt: bool
    shown: list[Caption] = field(default_factory=list)


class Desk:
    """What one mosque's Studio is doing. Every method is called under the desk's lock."""

    def __init__(self):
        self.lock = threading.Lock()
        self.run = ""
        self.n = 0
        self.device = 0
        self.state = "off"
        self.seen = self.since = float("-inf")  # last report; since when it says it is getting ready
        self.held = float("-inf")  # not trusted with the work before then
        self.on_air = self.muted = self.warm = False
        self.engine_seen = float("-inf")
        self.other_seen = float("-inf")  # last captions of the orchestrator's own process
        self.floor = float("-inf")  # speech that began before then was the other's to show
        self.did = False  # the Studio was producing the captions at its last report
        self.machine = True  # the mosque accepts automatic translation, not only the sure texts
        self.meaning: Meaning | None = None
        self.waiting: collections.deque[_Sentence] = collections.deque()
        self.asked: dict[int, str] = {}  # sentences being translated by the Studio
        self.number = 0
        self.out_run, self.out_n = uuid.uuid4().hex, 0
        self.lines: collections.deque[tuple[int, float, float, dict]] = collections.deque(maxlen=KEPT_LINES)
        self.line = 0

    # -- who does the work

    def engine(self, on_air: bool, muted: bool, warm: bool, now: float) -> None:
        self.on_air, self.muted, self.warm, self.engine_seen = on_air, muted, warm, now
        self._expire(now)

    def _expire(self, now: float) -> None:
        if self.state != "off" and now - self.seen >= SILENCE_S:
            self._leave(now)

    def _leave(self, now: float) -> None:
        """The Studio stops working: what it was translating is not shown, and it does not come back at once."""
        if self.state != "off" and self.on_air:
            self.held = now + HOLD_S
        self.state, self.did = "off", False
        self._forget()

    def _forget(self) -> None:
        while self.waiting:
            self._keep(self.waiting.popleft())
        self.asked.clear()

    def drop(self) -> None:
        """Nothing is translated any more: the sentences that were being go without."""
        self.asked.clear()
        for sentence in self.waiting:
            sentence.parts = [part for part in sentence.parts if not isinstance(part, tuple)]

    def _keep(self, sentence: _Sentence) -> None:
        self.line += 1
        words = draft.said(sentence.heard, sentence.shown, sentence.doubt, "studio")
        self.lines.append((self.line, sentence.ended - sentence.seconds, sentence.ended, words))

    def working(self, now: float) -> bool:
        """The Studio produces the captions: nobody else does."""
        self._expire(now)
        return self.state in WORKING and now >= self.held

    def claims(self, now: float) -> bool:
        """It does, or is getting ready to: nobody else starts."""
        self._expire(now)
        ready = self.state in ("starting", "downloading") and now - self.since < STARTING_S
        return now >= self.held and (ready or self.state in WORKING)

    def wanted(self, now: float) -> tuple[bool, bool]:
        """(work now or in a moment, have the models ready)."""
        soon = now - self.engine_seen < ENGINE_TTL_S and (self.on_air or self.warm)
        return soon and now >= self.held, soon and (not self.on_air or now < self.held)

    # -- the work

    def report(self, device: int, body: dict, quran: Quran, now: float) -> list[dict]:
        """Takes a report; returns the sentences to translate. One sent again (lost answer) gets them again."""
        self._expire(now)
        if body["run"] == self.run and device == self.device and body["n"] <= self.n:
            self.seen = now
            return self._to_translate(self.asked)
        if body["run"] != self.run or device != self.device:
            self.run, self.device = body["run"], device
            self._forget()
            self.meaning = None
        self.n, self.seen = body["n"], now
        state = body["state"]
        if state in ("starting", "downloading"):
            if self.state not in ("starting", "downloading"):
                self.since = now
            self.state = state
        elif state in WORKING:
            self.state = state
        else:
            self._leave(now)
        for item in body["translated"]:
            self._french(item["id"], item["text"])
        new: list[int] = []
        if self.working(now) and not self.did and now - self.other_seen < OTHER_S:
            self.floor = now
        self.did = self.working(now)
        if self.did and self.on_air and not self.muted and now - self.engine_seen < ENGINE_TTL_S:
            for item in body["heard"]:
                new += self._hear(item, quran, now)
        return self._to_translate(new)

    def _to_translate(self, numbers) -> list[dict]:
        return [{"id": n, "text": self.asked[n], "prompt": prompt(self.asked[n])} for n in numbers if n in self.asked]

    def _hear(self, item: dict, quran: Quran, now: float) -> list[int]:
        if self.meaning is None:
            self.meaning = Meaning(quran, machine=self.machine)
        ended, seconds = now - item["age_ms"] / 1000, item["duration_ms"] / 1000
        if ended - seconds < self.floor:
            return []
        heard = Heard(
            item["text"],
            item["lang"],
            float(item.get("confidence") or 0.0),
            sure=item["sure"],
            words=tuple((w, float(s), float(e)) for w, s, e in item["words"]),
            levels=tuple(item["levels"]),
            model=item["model"],
        )
        parts, asked = [], []
        late = now - ended > MAX_AGE_S
        for part in self.meaning.plan(heard, ended - seconds, ended):
            if isinstance(part, Pending):
                if late:
                    continue
                self.number += 1
                self.asked[self.number] = part.ask
                asked.append(self.number)
                parts.append((self.number, part))
            elif not late:
                parts.append(part)
        doubt = self.meaning.doubt or not heard.sure
        self.waiting.append(_Sentence(now + TRANSLATION_S, parts, ended, seconds, heard, doubt))
        return asked

    def _french(self, number: int, french: str) -> None:
        if self.asked.pop(number, None) is None or self.meaning is None:
            return
        for sentence in self.waiting:
            for i, part in enumerate(sentence.parts):
                if isinstance(part, tuple) and part[0] == number:
                    sentence.parts[i : i + 1] = self.meaning.translated(part[1], tidy(french))
                    return

    def release(self, now: float) -> list[Caption]:
        """What can be shown now, in the order it was said: a sentence waits for the translation of the one before."""
        out: list[Caption] = []
        while self.waiting:
            sentence = self.waiting[0]
            while sentence.parts:
                part = sentence.parts[0]
                if isinstance(part, tuple):
                    if now < sentence.until:
                        return out
                    self.asked.pop(part[0], None)
                else:
                    sentence.shown.append(part)
                    out.append(part)
                sentence.parts.pop(0)
            self._keep(self.waiting.popleft())
        return out


_lock = threading.Lock()
_desks: dict[int, Desk] = {}
_quran: Quran | None = None


def _desk(mosque_id: int) -> Desk:
    with _lock:
        return _desks.setdefault(mosque_id, Desk())


def _text() -> Quran:
    """The Quran, indexed at the first use: the same for every mosque."""
    global _quran
    with _lock:
        if _quran is None:
            from ..pipeline.quran import load_verses

            _quran = Quran(load_verses())
        return _quran


def _publish(mosque_id: int, desk: Desk, now: float) -> None:
    shown = desk.release(now)
    if not desk.claims(now):
        return
    desk.out_n += 1
    segments = [{"text": c.text, "kind": c.kind, "ref": c.ref} for c in shown]
    state = desk.state if desk.state in ("starting", "downloading") else "studio"
    captions_live.publish(mosque_id, desk.out_run, desk.out_n, segments, state, now)


def report(mosque_id: int, device_id: int, body: dict, now: float | None = None, machine: bool = True) -> dict:
    """A report of the publishing Studio; the answer it is given. `machine`: sentences may be translated."""
    now = time.time() if now is None else now
    quran = _text()
    desk = _desk(mosque_id)
    with desk.lock:
        if machine != desk.machine:
            desk.machine, desk.meaning = machine, None
            if not machine:
                desk.drop()
        translate = desk.report(device_id, body, quran, now)
        _publish(mosque_id, desk, now)
        wanted, warm = desk.wanted(now)
    return {"wanted": wanted, "warm": warm, "translate": translate}


def for_engine(mosque_id: int, on_air: bool, muted: bool, warm: bool, after: int, now: float | None = None) -> dict:
    """What the mosque's orchestrator is told, and what it tells: whether a khutba is on air. `lines` are the
    sentences numbered above `after`, for the draft of the transcript; those it says it has are forgotten."""
    now = time.time() if now is None else now
    desk = _desk(mosque_id)
    with desk.lock:
        desk.engine(on_air, muted, warm, now)
        _publish(mosque_id, desk, now)
        while desk.lines and desk.lines[0][0] <= after:
            desk.lines.popleft()
        if after > desk.line:  # this process started again since: its numbers did too
            after = 0
        given = [line for line in desk.lines if line[0] > after][:20]
        lines = [
            {"start_age_s": round(now - start, 2), "end_age_s": round(now - end, 2), **words}
            for _n, start, end, words in given
        ]
        last = given[-1][0] if given else after
        return {"claims": desk.claims(now), "working": desk.working(now), "lines": lines, "last": last}


def yields(mosque_id: int, now: float | None = None) -> bool:
    """The orchestrator's own process just produced captions: may they be shown? Not while the Studio does the work."""
    now = time.time() if now is None else now
    desk = _desk(mosque_id)
    with desk.lock:
        if desk.working(now):
            return False
        desk.other_seen = now
        return True


def clear(mosque_id: int) -> None:
    """The setting was turned off, or another device took the live."""
    with _lock:
        _desks.pop(mosque_id, None)


def reset() -> None:
    with _lock:
        _desks.clear()
