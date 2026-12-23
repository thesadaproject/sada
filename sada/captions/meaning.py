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
from collections.abc import Callable, Iterable
from dataclasses import dataclass

import numpy as np
from rapidfuzz import fuzz, process

from ..pipeline import glossary, honorifics
from ..pipeline.arabic import normalize
from ..pipeline.language import translit_ratio
from ..pipeline.repair import is_boilerplate
from ..pipeline.verses import INTRO, MIN_OWN, THRESH, WIN, announced_at, enough, formula_words, loose_piece
from ..text import arabic_ratio, has_arabic
from . import formulas
from .asr import Heard
from .doubt import doubtful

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
FIRM_COVERED = 10  # fewer words, left in the middle of a verse for others: a hadith may open with the same ones
REPEAT_S = 60.0
EXCERPT_MARGIN = 0.08
EXCERPT_FROM = 200  # letters: a shorter verse is always shown whole
MAX_CHARS = 420  # a long verse is cut at a clause: a screen is read in a few seconds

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
    places: list[tuple[int, int]]  # words heard of each of `verses`: first, and after the last
    shares: list[tuple[float, float]]  # which part of each of `verses` was recited, 0 to 1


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
        #: Whole verses shorter than a window, looked for word for word inside longer speech.
        short: dict[str, list[int]] = {}
        for i, n in enumerate(self.length):
            if n == WIN - 1:
                short.setdefault(verses[i]["norm"], []).append(i)
        self.short = {text: at[0] for text, at in short.items() if len(at) == 1}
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
        places: list[tuple[int, int]] = []
        shares: list[tuple[float, float]] = []
        known = formula_words(heard)
        for i0, i1, positions in self._passages(hits, heard):
            if i1 <= fresh:
                continue  # wholly in the previous utterance
            left = len(heard) - self._trim(heard, i0, i1, positions)[1] >= 2  # something else was said after it
            for v in sorted({self.owner[p] for p in positions}):
                said = [p for p in positions if self.owner[p] == v]
                covered, end = len(said), self.first[v] + self.length[v] - 1
                if left and covered < FIRM_COVERED and max(said) == max(positions) < end - 1:
                    continue
                a, b = self._trim(heard, i0, i1, said)
                if covered < self.length[v] and known[a:b].count(False) < MIN_OWN:
                    continue  # a formula says the same words
                if enough(covered, self.length[v]):
                    verses.append(v)
                    places.append((a, b))
                    begun = min(said) - self.first[v]
                    shares.append((begun / self.length[v], (max(said) + 1 - self.first[v]) / self.length[v]))
            quran[i0:i1] = [True] * (i1 - i0)
        whole = " ".join(heard[fresh:])
        if not all(quran[fresh:]) and len(heard) - fresh >= WIN:
            row = process.cdist([whole], self.surah_texts, scorer=fuzz.partial_ratio, workers=self.threads)
            if row.max() >= SUSPECT_WHOLE:
                quran[fresh:] = [True] * (len(heard) - fresh)
        if not verses and (v := self._exactly(heard[fresh:])) is not None:
            verses, places, shares = [v], [(fresh, len(heard))], [(0.0, 1.0)]
            quran[fresh:] = [True] * (len(heard) - fresh)
        for at in range(fresh, len(heard) - WIN + 2):
            v, stop = self.short.get(" ".join(heard[at : at + WIN - 1])), at + WIN - 1
            if v is not None and all(stop <= i0 or at >= i1 for i0, i1 in places):
                n = sum(1 for i0, _i1 in places if i0 < at)
                verses.insert(n, v)
                places.insert(n, (at, stop))
                shares.insert(n, (0.0, 1.0))
                quran[at:stop] = [True] * (stop - at)
        return Found(verses, quran, places, shares)

    def _trim(self, heard: list[str], i0: int, i1: int, positions: Iterable[int]) -> tuple[int, int]:
        """The words of the passage that come from there: its first and last windows overlap what was said around."""
        verse = [self.words[p] for p in sorted(positions)]
        alike = process.cdist(heard[i0:i1], verse, scorer=fuzz.ratio, score_cutoff=70)
        # the best alignment in order, each word of the verse once: (score, first and last words heard in it)
        line = [(0.0, -1, -1)] * (len(verse) + 1)
        for i in range(i1 - i0):
            above, line = line, [(0.0, -1, -1)]
            for k in range(len(verse)):
                best = max(above[k + 1], line[k], key=lambda cell: cell[0])
                if alike[i][k] and above[k][0] + alike[i][k] > best[0]:
                    first = above[k][1] if above[k][1] >= 0 else i
                    best = (above[k][0] + float(alike[i][k]), first, i)
                line.append(best)
        _score, first, last = line[-1]
        return (i0 + first, i0 + last + 1) if first >= 0 else (i0, i1)

    def _exactly(self, words: list[str]) -> int | None:
        """The one verse made of exactly these words: they may also be found inside longer ones."""
        text = " ".join(words)
        same = [v for v, n in enumerate(self.length) if n == len(words) and self.verses[v]["norm"] == text]
        return same[0] if len(same) == 1 else None

    def _short(self, heard: list[str], quran: list[bool]) -> Found:
        """Fewer words than a window: only a whole verse, nearly word for word."""
        if len(heard) < MIN_WORDS:
            return Found([], quran, [], [])
        text = " ".join(heard)
        same = [
            v
            for v, n in enumerate(self.length)
            if abs(n - len(heard)) <= 1 and fuzz.ratio(text, self.verses[v]["norm"]) >= 88
        ]
        near = bool(same) or process.extractOne(text, self.keys, scorer=fuzz.partial_ratio, score_cutoff=88) is not None
        if (exact := self._exactly(heard)) is not None:
            same = [exact]
        one = len(same) == 1
        whole = [(0.0, 1.0)] if one else []
        return Found(same if one else [], [near] * len(heard), [(0, len(heard))] if one else [], whole)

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


def excerpt(text: str, part: tuple[float, float], limit: int = MAX_CHARS) -> str:
    """The clauses of a long verse that were recited: `part` of its words, in Arabic, taken for the same part of its
    letters in French, with a margin since the two languages do not order a sentence alike."""
    text = " ".join(text.split())
    if len(text) <= EXCERPT_FROM or (len(text) <= limit and part[1] - part[0] > 0.8):
        return text
    low, high = (part[0] - EXCERPT_MARGIN) * len(text), (part[1] + EXCERPT_MARGIN) * len(text)
    starts = [0, *(m.end() + 1 for m in _CLAUSE.finditer(text))]
    start = max((s for s in starts if s <= max(low, 0)), default=0)
    ends = [m.end() for m in _CLAUSE.finditer(text) if m.end() >= high]
    end = ends[0] if ends else len(text)
    out = text[start:end] if end - start <= limit else shorten(text[start:], limit)
    if end - start <= limit and end < len(text):
        out = out.rstrip(" ,;:") + " […]"
    return ("[…] " if start else "") + out


def _allah(found: re.Match) -> str:
    """« Dieu » said of Allah: the word the speaker used, elided where French wants it."""
    return f"{found[1][:-1]}'Allah" if found[1] else "Allah"


def polish(french: str, source: str) -> str | None:
    """The translation as it is shown, or None when the model visibly failed."""
    text = " ".join(french.split())
    if not text or has_arabic(text) or looping(text) or len(text) > 4 * len(source) + 40:
        return None
    if len(_LATIN_WORD.findall(text)) < 2 or doubtful(source, text):
        return None
    if any(w.endswith(("الله", "لله", "اللهم")) for w in normalize(source).split()):
        text = _DIEU.sub(_allah, text)
    text = honorifics.apply(text, "fr", "short")
    return shorten(text[0].upper() + text[1:])


def _holds(formula: tuple[int, int], verse: tuple[int, int]) -> bool:
    return formula[0] <= verse[0] and verse[1] <= formula[1]


class Meaning:
    """Turns transcripts into captions. Keeps a few words of the last utterance, and which verses were just shown."""

    def __init__(self, quran: Quran, translate: Callable[[str], str] = lambda _text: "", machine: bool = True):
        """`machine`: sentences may be translated automatically; without it, only sure texts come out (published
        translation of the Quran, fixed formulas, what was said in French)."""
        self.quran, self.translate, self.machine = quran, translate, machine
        self._recited: int | None = None  # the verse the last utterance ended on
        self._piece: tuple[int, float, float] | None = None  # the last piece of a verse heard, proved or not
        self._tail: list[str] = []
        self._tail_end = -1e9
        self._announced = False  # the last utterance ended on « Allah a dit »
        self._shown: dict[int, float] = {}
        self._last = ""
        self.doubt = False  # the last utterance resembled the Quran without being recognised

    def reset(self) -> None:
        self._tail, self._tail_end, self._announced, self._last = [], -1e9, False, ""
        self._recited = self._piece = None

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
            or (looping(text) and not formulas.find(normalize(text).split()))
        ):
            self.reset()
            return []
        if arabic_ratio(text) < 0.3:
            self.reset()
            return self._french(text)
        said = self._arabic(text, start, end, remote_french if self.machine else None, heard.sure)
        return said if self.machine else [item for item in said if isinstance(item, Caption)]

    def _french(self, text: str) -> list[Caption]:
        if len(_LATIN_WORD.findall(text)) < MIN_WORDS or translit_ratio(text) > 0.3:
            return []  # Arabic written in Latin letters is no French
        return self._once(shorten(honorifics.apply(glossary.correct(text), "fr", "short")))

    def _once(self, text: str) -> list[Caption]:
        if text == self._last:
            return []
        self._last = text
        ref = formulas.VERSES.get(text)  # a piece of a verse, in its published translation
        return [Caption(text, "verse", ref) if ref else Caption(text)]

    def _arabic(
        self, text: str, start: float, end: float, remote_french: str | None, sure: bool = True
    ) -> list[Caption | Pending]:
        spoken: list[str] = []  # as heard, one entry per normalised word
        words: list[str] = []
        alone = ""  # « و » written apart belongs to the next word
        for token in text.split():
            if normalize(token) == "و":
                alone = token
                continue
            for word in normalize(alone + token).split():
                words.append(word)
                spoken.append(alone + token)
            alone = ""
        follows = start - self._tail_end <= CONTEXT_S
        context = self._tail if follows else []
        announced = follows and self._announced
        reciting = self._recited if follows else None
        piece = self._piece if follows else None
        self._recited = self._piece = None
        self._tail, self._tail_end, self._announced = words[-CONTEXT_WORDS:], end, False
        if len(words) < MIN_WORDS:
            return []
        found = self.quran.search(context + words, fresh=len(context))
        recited = found.quran[len(context) :]
        places = [(max(0, i0 - len(context)), i1 - len(context)) for i0, i1 in found.places]
        ritual = [(start, stop) for start, stop, _french in formulas.find(words, every=True)]
        # a verse is shown in its published translation; a formula only wins over a piece of verse it contains
        sung = [
            (start, stop, french)
            for start, stop, french in formulas.find(words)
            if all(stop <= i0 or start >= i1 or _holds((start, stop), (i0, i1)) for i0, i1 in places)
        ]
        for start, stop, _french in sung:
            recited[start:stop] = [False] * (stop - start)
        if found.verses:
            v, (begun, over) = found.verses[0], found.shares[0]
            if piece and piece[0] == v and piece[1] < begun <= piece[2]:  # the same verse goes on: one longer piece
                found.shares[0] = (piece[1], over)
            self._piece = (found.verses[-1], *found.shares[-1])
        certain = [
            (v, i0, i1, part)
            for v, (i0, i1), part in zip(found.verses, places, found.shares, strict=True)
            if not any(_holds((start, stop), (i0, i1)) for start, stop, _french in sung)
            # « there is no god but Allah », give or take a word, does not tell the verse that quotes it
            and self._certain(v, part, i0, words, announced, reciting)
            and (i1 - i0 >= self.quran.length[v] or not any(_holds((a - 1, b + 1), (i0, i1)) for a, b in ritual))
        ]
        verses = [(i0, caption) for v, i0, _i1, part in certain if (caption := self._verse(v, end, part))]
        if certain and certain[-1][2] >= len(words) - SHIFT:
            self._recited = certain[-1][0]
        self.doubt = any(recited) and not verses and not sung
        captions = [caption for _at, caption in verses]
        if not sure:  # hardly Arabic to the ear: only what is recognised word for word is worth showing
            said = sorted([*verses, *((start, french) for start, _stop, french in sung)], key=lambda x: x[0])
            return [c for _at, x in said for c in ([x] if isinstance(x, Caption) else self._once(x))]
        # what follows an announcement is recited, whether it was recognised or not
        blocked = len(words) if announced and not any(recited) else 0
        joined = " ".join(words)
        for intro in INTRO.finditer(joined):
            first = len(joined[: intro.start()].split())
            after = len(joined[: intro.end()].split())
            recited[first:] = (
                [True] * (len(words) - first)
                if not any(recited[after:])
                else [r or n < after - first for n, r in enumerate(recited[first:])]
            )
            for start, stop, _french in sung:
                if first <= start and stop <= after:  # the announcement is itself a formula
                    recited[start:stop] = [False] * (stop - start)
            self._announced = len(words) - after < MIN_WORDS
        recited[:blocked] = [True] * blocked
        if honorifics.vocalised(text) and not all(recited):
            # speech is written bare: a vowelled text is a recitation
            recited = [not any(start <= n < stop for start, stop, _french in sung) for n in range(len(words))]
        if not any(recited) and remote_french and sum(stop - start for start, stop, _f in sung) < len(words):
            sung = []
        return self._speech(spoken, words, recited, remote_french, captions, sung)

    def _certain(
        self, v: int, part: tuple[float, float], at: int, words: list[str], announced: bool, reciting: int | None
    ) -> bool:
        """The end of a verse is also said for itself, in an opening or an invocation: less than half of a verse, begun
        in its middle, only names it when it was announced or goes on with the verse just recognised (`reciting`)."""
        length = self.quran.length[v]
        if (
            not loose_piece(round(part[0] * length), round(part[1] * length), length)
            or announced
            or announced_at(words, at)
        ):
            return True
        # speech that only resembles the Quran is no recitation to go on with
        return reciting is not None and v - reciting in (0, 1)

    def _verse(self, v: int, now: float, part: tuple[float, float]) -> Caption | None:
        seen, self._shown[v] = self._shown.get(v), now
        verse = self.quran.verses[v]
        if (seen is not None and now - seen < REPEAT_S) or not (verse.get("fr") or "").strip():
            return None
        return Caption(excerpt(verse["fr"], part), "verse", f"{verse['surah']}:{verse['ayah']}")

    def _speech(
        self,
        spoken: list[str],
        words: list[str],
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
            # crumbs beside a recitation are misheard Quran, and a garbled hadith is no sentence to translate
            if stop - n >= (WIN if any(recited) else MIN_WORDS) and not formulas.garbled(words[n:stop]):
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
