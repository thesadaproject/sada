"""What may be shown of an utterance: a published verse, a fixed formula, a translated sentence, or nothing.

One rule stands above the others: the Quran is never machine-translated. A passage recognised in the Quran is shown
in the published translation (Hamidullah) with its reference; a passage that resembles the Quran without being
recognised for certain (misheard, common to several verses, too short) shows nothing. The same goes for what follows
« Allah a dit »: whatever was not recognised there is dropped.

The Quran is compared as running text, by windows of 5 words, so that a verse is found across two utterances and
short verses recited one after the other are found too. Thresholds were set on transcripts of real sermons: ordinary
speech stays below 79 on a window and 71 on a whole utterance; misheard recitation stands above.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from rapidfuzz import fuzz, process

from ..pipeline import glossary, honorifics
from ..pipeline.arabic import normalize
from ..pipeline.language import translit_ratio
from ..pipeline.repair import is_boilerplate
from ..pipeline.verses import THRESH, WIN
from ..text import arabic_ratio, has_arabic
from . import formulas
from .asr import Heard
from .formulas import FIXED

SUSPECT_WINDOW = 79.0
SUSPECT_WHOLE = 74.0
MIN_LOGPROB = -0.42  # below: the recogniser is guessing, and a translation of a guess is an invention
NO_SPEECH = 0.6
MIN_WORDS = 3
CONTEXT_WORDS = WIN - 1  # words of the previous utterance looked at with this one
CONTEXT_S = 2.0
SHIFT = 2  # words a mishearing may add or lose within one recitation
RIVAL_MARGIN = 4.0  # another place of the Quran this close to the best one: which verse it is stays unknown
RIVAL_KEYS = 24
MIN_COVERED = 7  # words of a long verse that are enough to name it
MIN_COVERAGE = 0.4
REPEAT_S = 60.0
MAX_CHARS = 420  # a long verse is cut at a clause: a screen is read in a few seconds
FIXED_MATCH = 78.0

#: Announces a quotation of the Quran: what follows is recited, never translated here.
_INTRO = re.compile(
    r"(?:^| )[وف]?(?:قال|يقول) (?:الله|الحق|ربنا|ربكم|المولي)(?: (?:سبحانه|وتعالي|تعالي|تبارك|عز|وجل|جل|وعلا|في|كتابه|"
    r"الكريم|العزيز|محكم|القران|محكم التنزيل))*|"
    r"(?:^| )[وف]?(?:قوله|بقوله|لقوله) (?:تعالي|سبحانه|عز وجل|جل وعلا)|"
    r"اعوذ بالله(?: السميع العليم)? من الشيطان الرجيم"
)
_LATIN_WORD = re.compile(r"[^\W\d_]+")
_CLAUSE = re.compile(r"[.;:,!?»)](?=\s)")
_DIEU = re.compile(r"(?<![Uu]n )(?<!seul )(?<!cun )\b(?:([Dd]e|[Qq]ue|[Ll]orsque|[Pp]uisque|[Jj]usque) )?Dieu\b")
#: Formulas of respect, taken out before translating: they lengthen every sentence and come back garbled. The French
#: ones are put back by `honorifics`.
_RESPECT = re.compile(
    r"صل[ىي] الله (?:تعالى )?علي\S*(?: وعلى)?(?: و?[آا]له)?(?: وصحبه)?(?: و(?:سلم|سل|سيد)\S*)?|"
    r"علي\S* (?:الصلاة و ?)?السلام|رض(?:ي|وان) الله (?:تعالى )?(?:عن|علي)\S+|^وسلم(?= )|"
    r"(?:عز وجل|(?:جل|سل|جن) وعلا|سبحانه وتعالى|تبارك وتعالى)"
)
#: « عباد الله » opens a sentence of a khutba; without its vocative the model makes « brothers of Allah » of it.
_CALL = re.compile(r"(?:(?<=^)|(?<=^و)|(?<=وكونوا ))(?:أيها |يا )?عباد الله(?= )")
_VOWELS = re.compile("[\u064b-\u0652\u0670\u0640]")


@dataclass(frozen=True)
class Caption:
    text: str
    kind: str = "speech"  # "speech" | "verse"
    ref: str | None = None


@dataclass(frozen=True)
class Pending:
    """A sentence that needs the translation model. `ask` is what the model is given, `said` what was heard."""

    ask: str
    said: str


@dataclass
class Found:
    verses: list[int]  # indices of the verses recognised for certain, in reading order
    quran: list[bool]  # for each word heard: it belongs to the Quran, or resembles it too much


class Quran:
    """The Quran as running text, searched by windows of `WIN` words."""

    def __init__(self, verses: list[dict], threads: int = 2):
        self.verses, self.threads = verses, max(1, threads)
        self.words: list[str] = []
        self.owner: list[int] = []  # verse of each word
        self.first: list[int] = []  # position of the first word of each verse
        self.length: list[int] = []
        places: dict[str, list[int]] = {}
        surahs: dict[int, list[int]] = {}
        for i, verse in enumerate(verses):
            words = verse["norm"].split()
            surahs.setdefault(verse["surah"], []).extend(range(len(self.words), len(self.words) + len(words)))
            self.first.append(len(self.words))
            self.length.append(len(words))
            self.words += words
            self.owner += [i] * len(words)
        for positions in surahs.values():
            for p in positions[: max(0, len(positions) - WIN + 1)]:
                places.setdefault(" ".join(self.words[p : p + WIN]), []).append(p)
        self.keys = list(places)
        self.places = list(places.values())
        self.surah_texts = []  # pieces long enough for an utterance, overlapping by half
        for positions in surahs.values():
            words = [self.words[p] for p in positions]
            for start in range(0, max(1, len(words) - 30), 30):
                self.surah_texts.append(" ".join(words[start : start + 60]))

    def _slice(self, start: int, count: int) -> str:
        return " ".join(self.words[max(0, start) : start + count])

    def search(self, heard: list[str], fresh: int = 0) -> Found:
        """`fresh` is the index of the first word of the current utterance (what precedes is context)."""
        quran = [False] * len(heard)
        if len(heard) < WIN:
            return self._short(heard, quran)
        windows = [" ".join(heard[i : i + WIN]) for i in range(len(heard) - WIN + 1)]
        scores = process.cdist(windows, self.keys, scorer=fuzz.ratio, workers=self.threads, dtype="uint8")
        best = scores.max(axis=1)
        for i, score in enumerate(best):
            if score >= SUSPECT_WINDOW:
                quran[i : i + WIN] = [True] * WIN
        hits: list[tuple[int, int]] = []  # (window heard, position in the Quran)
        for i in np.flatnonzero(best >= THRESH):
            for k in np.flatnonzero(scores[i] >= max(THRESH, best[i] - RIVAL_MARGIN))[:RIVAL_KEYS]:
                hits += [(int(i), p) for p in self.places[k]]
        verses: list[int] = []
        for i0, i1, positions in self._passages(hits, heard):
            if i1 <= fresh:
                continue  # wholly in the previous utterance
            for v in sorted({self.owner[p] for p in positions}):
                covered = sum(1 for p in positions if self.owner[p] == v)
                share = covered / self.length[v]
                if covered >= MIN_COVERED or (share >= MIN_COVERAGE and covered >= min(WIN, self.length[v])):
                    verses.append(v)
            quran[i0:i1] = [True] * (i1 - i0)
        whole = " ".join(heard[fresh:])
        if not all(quran[fresh:]) and len(heard) - fresh >= WIN:
            row = process.cdist([whole], self.surah_texts, scorer=fuzz.partial_ratio, workers=self.threads)
            if row.max() >= SUSPECT_WHOLE:
                quran[fresh:] = [True] * (len(heard) - fresh)
        return Found(verses, quran)

    def _short(self, heard: list[str], quran: list[bool]) -> Found:
        """Fewer words than a window: only a whole verse, nearly word for word."""
        if len(heard) < MIN_WORDS:
            return Found([], quran)
        text = " ".join(heard)
        same = [
            v
            for v, n in enumerate(self.length)
            if abs(n - len(heard)) <= 1 and fuzz.ratio(text, self.verses[v]["norm"]) >= 88
        ]
        near = bool(same) or process.extractOne(text, self.keys, scorer=fuzz.partial_ratio, score_cutoff=88) is not None
        return Found(same if len(same) == 1 else [], [near] * len(heard))

    def _passages(self, hits: list[tuple[int, int]], heard: list[str]):
        """The recited passages: windows that advance together through the Quran, the best place for each."""
        groups: list[list[tuple[int, int]]] = []
        by_shift: dict[int, list[tuple[int, int]]] = {}
        for i, p in sorted(hits, key=lambda h: (h[1] - h[0], h[0])):
            by_shift.setdefault(p - i, []).append((i, p))
        for shift in sorted(by_shift):
            if groups and shift - (groups[-1][-1][1] - groups[-1][-1][0]) <= SHIFT:
                groups[-1] += by_shift[shift]
            else:
                groups.append(list(by_shift[shift]))
        passages = []
        for group in groups:
            i0, i1 = min(i for i, _p in group), max(i for i, _p in group) + WIN
            positions = {p + k for _i, p in group for k in range(WIN)}
            start = min(positions)
            score = fuzz.ratio(" ".join(heard[i0:i1]), self._slice(start, max(positions) + 1 - start))
            passages.append((len({i for i, _p in group}), score, i0, i1, positions))
        passages.sort(key=lambda g: (-g[0], -g[1]))
        kept: list[tuple[int, int, set[int]]] = []
        for windows, score, i0, i1, positions in passages:
            if any(min(i1, b) - max(i0, a) > SHIFT for a, b, _p in kept):
                continue  # those words already have a better place
            rivals = [
                g
                for g in passages
                if g[4] is not positions
                and g[0] >= windows - 1
                and g[1] >= score - RIVAL_MARGIN
                and min(i1, g[3]) - max(i0, g[2]) >= (i1 - i0) - 1
            ]
            kept.append((i0, i1, set() if rivals else positions))
        return sorted(kept, key=lambda k: k[0])


def fixed(words: list[str]) -> str | None:
    """French of an utterance made (almost) only of formulas whose translation is known."""
    text = " ".join(words)
    if len(words) < MIN_WORDS:
        return None
    said = []
    covered = [False] * len(text)
    for formula, french in sorted(FIXED.items(), key=lambda f: -len(f[0])):
        if len(formula) > len(text) * 1.25:
            continue
        at = fuzz.partial_ratio_alignment(
            formula, text, score_cutoff=formulas.SHORT_MATCH if formula.count(" ") < 4 else FIXED_MATCH
        )
        if at is None or sum(covered[at.dest_start : at.dest_end]) > 0.3 * len(formula):
            continue
        covered[at.dest_start : at.dest_end] = [True] * (at.dest_end - at.dest_start)
        said.append((at.dest_start, french))
    if not any(french for _at, french in said) or len(said) > 3 or covered.count(False) > max(8, 0.25 * len(text)):
        return None
    return " ".join(french for _at, french in sorted(said) if french)


def looping(text: str) -> bool:
    """The same words over and over: a model that lost the thread."""
    words = text.lower().split()
    if len(words) < 8:
        return False
    if len(set(words)) < 0.4 * len(words):
        return True
    return any(words[i : i + 3] == words[i + 3 : i + 6] == words[i + 6 : i + 9] for i in range(len(words) - 8))


def shorten(text: str, limit: int = MAX_CHARS) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cuts = [m.start() for m in _CLAUSE.finditer(text[:limit])]
    cut = cuts[-1] if cuts and cuts[-1] > limit // 2 else text[:limit].rfind(" ")
    return text[:cut].rstrip(" ,;:") + " […]"


def _allah(found: re.Match) -> str:
    """« Dieu » said of Allah: the word the speaker used, elided where French wants it."""
    return f"{found[1][:-1]}'Allah" if found[1] else "Allah"


def polish(french: str, source: str) -> str | None:
    """The translation as it is shown, or None when the model visibly failed."""
    text = " ".join(french.split())
    if not text or has_arabic(text) or looping(text) or len(text) > 4 * len(source) + 40:
        return None
    if len(_LATIN_WORD.findall(text)) < 2:
        return None
    if any(w.endswith(("الله", "لله", "اللهم")) for w in normalize(source).split()):
        text = _DIEU.sub(_allah, text)
    text = honorifics.apply(text, "fr", "short")
    return shorten(text[0].upper() + text[1:])


class Meaning:
    """Turns transcripts into captions. Keeps a few words of the last utterance, and which verses were just shown."""

    def __init__(self, quran: Quran, translate: Callable[[str], str] = lambda _text: ""):
        self.quran, self.translate = quran, translate
        self._tail: list[str] = []
        self._tail_end = -1e9
        self._announced = False  # the last utterance ended on « Allah a dit »
        self._shown: dict[int, float] = {}
        self._last = ""
        self.doubt = False  # the last utterance resembled the Quran without being recognised

    def reset(self) -> None:
        self._tail, self._tail_end, self._announced, self._last = [], -1e9, False, ""

    def read(self, heard: Heard, start: float, end: float, remote_french: str | None = None) -> list[Caption]:
        """Captions of one utterance (`start`, `end` in seconds of the live). `remote_french` is a translation the
        remote provider already made of the whole utterance; it is only used when nothing in it is Quran."""
        out: list[Caption] = []
        for item in self.plan(heard, start, end, remote_french):
            out += [item] if isinstance(item, Caption) else self.translated(item, self.translate(item.ask))
        return out

    def translated(self, item: Pending, french: str) -> list[Caption]:
        """What is shown of a sentence once the model answered: nothing when it visibly failed."""
        shown = polish(french, item.said)
        return self._once(shown) if shown else []

    def plan(self, heard: Heard, start: float, end: float, remote_french: str | None = None) -> list[Caption | Pending]:
        """The same, in reading order, with what is still to be translated (the translator may be elsewhere)."""
        text = " ".join(heard.text.split())
        self.doubt = False
        if (
            not text
            or heard.logprob < MIN_LOGPROB
            or heard.no_speech >= NO_SPEECH
            or is_boilerplate(text)
            or looping(text)
        ):
            self.reset()
            return []
        if arabic_ratio(text) < 0.3:
            self.reset()
            return self._french(text)
        return self._arabic(text, start, end, remote_french, heard.sure)

    def _french(self, text: str) -> list[Caption]:
        if len(_LATIN_WORD.findall(text)) < MIN_WORDS or translit_ratio(text) > 0.3:
            return []  # Arabic written in Latin letters is no French
        return self._once(shorten(honorifics.apply(glossary.correct(text), "fr", "short")))

    def _once(self, text: str) -> list[Caption]:
        if text == self._last:
            return []
        self._last = text
        return [Caption(text)]

    def _arabic(
        self, text: str, start: float, end: float, remote_french: str | None, sure: bool = True
    ) -> list[Caption | Pending]:
        spoken: list[str] = []  # as heard, one entry per normalised word
        words: list[str] = []
        for token in text.split():
            for word in normalize(token).split():
                words.append(word)
                spoken.append(token)
        follows = start - self._tail_end <= CONTEXT_S
        context = self._tail if follows else []
        announced = follows and self._announced
        self._tail, self._tail_end, self._announced = words[-CONTEXT_WORDS:], end, False
        if len(words) < MIN_WORDS:
            return []
        if known := fixed(words):
            return self._once(known)
        sung = formulas.find(words)
        found = self.quran.search(context + words, fresh=len(context))
        recited = found.quran[len(context) :]
        self.doubt = any(recited) and not found.verses
        captions = [c for v in found.verses if (c := self._verse(v, end))]
        if not sure:  # hardly Arabic to the ear: only what is recognised word for word is worth showing
            return captions or [c for _s, _e, french in sung for c in self._once(french)]
        # what follows an announcement is recited, whether it was recognised or not
        blocked = len(words) if announced and not any(recited) else 0
        joined = " ".join(words)
        for intro in _INTRO.finditer(joined):
            first = len(joined[: intro.start()].split())
            after = len(joined[: intro.end()].split())
            recited[first:] = (
                [True] * (len(words) - first)
                if not any(recited[after:])
                else [r or n < after - first for n, r in enumerate(recited[first:])]
            )
            self._announced = len(words) - after < MIN_WORDS
        recited[:blocked] = [True] * blocked
        if honorifics.vocalised(text) and not all(recited):
            recited = [True] * len(words)  # speech is written bare: a vowelled text is a recitation
        if not any(recited) and remote_french:
            sung = []
        return self._speech(spoken, recited, remote_french, captions, sung)

    def _verse(self, v: int, now: float) -> Caption | None:
        seen, self._shown[v] = self._shown.get(v), now
        verse = self.quran.verses[v]
        if (seen is not None and now - seen < REPEAT_S) or not (verse.get("fr") or "").strip():
            return None
        return Caption(shorten(verse["fr"]), "verse", f"{verse['surah']}:{verse['ayah']}")

    def _speech(
        self,
        spoken: list[str],
        recited: list[bool],
        remote_french: str | None,
        verses: list[Caption],
        sung: list[tuple[int, int, str]],
    ) -> list[Caption | Pending]:
        runs: list[tuple[int, str]] = []
        known = {start: (end, french) for start, end, french in sung if not any(recited[start:end])}
        n = 0
        while n < len(spoken):
            if recited[n]:
                n += 1
                continue
            if n in known:
                n = known[n][0]
                continue
            stop = next((k for k in range(n, len(spoken)) if recited[k] or k in known), len(spoken))
            if stop - n >= (WIN if any(recited) else MIN_WORDS):  # crumbs beside a recitation are misheard Quran
                runs.append((n, " ".join(spoken[n:stop])))
            n = stop
        first_verse = next((k for k, r in enumerate(recited) if r), len(spoken))
        before: list[Caption | Pending] = []
        after: list[Caption | Pending] = []
        for at, piece in sorted([*runs, *((start, "") for start in known)]):
            if not piece:
                (before if at < first_verse else after).extend(self._once(known[at][1]))
                continue
            side = before if at < first_verse else after
            if remote_french and not any(recited):
                side += self.translated(Pending("", piece), remote_french)
            else:
                bare = _CALL.sub("يا عباد الله،", _VOWELS.sub("", piece))
                bare = " ".join(_RESPECT.sub(" ", bare).split())
                if len(normalize(bare).split()) >= MIN_WORDS:
                    side.append(Pending(bare, piece))
        return before + verses + after
