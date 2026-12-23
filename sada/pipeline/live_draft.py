"""The words kept during the live (`captions/draft.py`) as the first draft of the transcript.

When they cover the session, the usual transcription is only run on what needs it: speech nobody transcribed, what was
said in French, misheard recitations, doubtful sentences. Those pieces of the sound are put end to end in one short
file, given to the backend chosen in the settings exactly like a whole session, and what comes back is put in its
place. With no draft, or one that covers too little, nothing changes: the caller transcribes everything.

The result is a transcript like any other, to be validated by a human like any other; `draft` in it says what came
from the live.
"""

from __future__ import annotations

import json
import time
import wave
from pathlib import Path

import numpy as np

from .. import session_media
from ..captions.draft import FILE, LEVEL_S
from ..captions.draft import levels as loudness
from ..i18n import _
from . import glossary
from .language import measure as measure_language

RATE = 16000
MIN_COVERED = 0.6  # share of the speech the live transcribed, in any language: below, it did not work well
MIN_KEPT = 0.15  # share of the speech that need not be done again: below, there is nothing to gain
MIN_CONFIDENCE = -0.42
SEARCH_S = 10.0  # how far from where the live put it an utterance is looked for
BLOCK = 8  # utterances placed together
MIN_MATCH = 0.6
EDGE_S = 0.3
MERGE_S = 1.5
MIN_GAP_S = 1.0  # less speech than this between two utterances is a cut word, already in one of them
SILENCE_S = 1.0
MIN_LOST_S = 4.0  # speech left without text after the second pass, long enough to be a sentence


def load(run_dir: Path, data: dict, s: dict, media: session_media.Media) -> list[dict]:
    """Utterances of session `s`, in s from its start. A line cut short by a crash is skipped."""
    try:
        lines = (Path(run_dir) / FILE).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    numbers = session_media.indexes(data, s)
    said = []
    for line in lines:
        try:
            u = json.loads(line)
            k = numbers.index(u["recording"])
            if k and k >= len(media.offsets):
                continue  # not in the file that is processed
            shift = (media.offsets[k] if media.offsets else 0.0) - (media.start or 0.0)
            start, end = float(u["start"]) + shift, float(u["end"]) + shift
            if end > 0 and start < end and (media.end is None or start < media.end - (media.start or 0.0)):
                said.append({**u, "text": str(u["text"]), "start": start, "end": end})
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return sorted(said, key=lambda u: u["start"])


def align(said: list[dict], audio: np.ndarray) -> list[dict]:
    """Puts each utterance where its loudness is found in the recording. One that is not found, or whose loudness was
    not kept, is left out: the times of the live alone may be seconds away."""
    said = [u for u in said if u.get("levels")]
    heard = np.array(loudness(audio.tobytes()), np.float32)
    placed = []
    for n in range(0, len(said), BLOCK):
        block = said[n : n + BLOCK]
        first = block[0]["start"]
        size = round((block[-1]["end"] - first) / LEVEL_S) + 1
        shape, known = np.zeros(size, np.float32), np.zeros(size, bool)
        for u in block:
            at = round((u["start"] - first) / LEVEL_S)
            values = np.array(u.get("levels") or [], np.float32)[: size - at]
            shape[at : at + len(values)], known[at : at + len(values)] = values, True
        best = (0.0, 0)
        if known.any():  # always, but for a line somebody edited
            for shift in range(-round(SEARCH_S / LEVEL_S), round(SEARCH_S / LEVEL_S) + 1):
                at = round(first / LEVEL_S) + shift + np.flatnonzero(known)
                inside = (at >= 0) & (at < len(heard))
                if inside.mean() < 0.5:
                    continue
                a, b = shape[known][inside], heard[at[inside]]
                if a.std() > 0 and b.std() > 0:
                    best = max(best, (float(np.corrcoef(a, b)[0, 1]), shift))
        if best[0] >= MIN_MATCH:
            shift = best[1] * LEVEL_S
            placed += [{**u, "start": u["start"] + shift, "end": u["end"] + shift} for u in block]
    return placed


def speech(audio: np.ndarray) -> np.ndarray:
    """One boolean per 30 ms: somebody speaks."""
    import webrtcvad

    vad, size = webrtcvad.Vad(2), RATE * 30 // 1000
    raw = audio.tobytes()
    return np.array([vad.is_speech(raw[i : i + size * 2], RATE) for i in range(0, len(raw) - size * 2 + 1, size * 2)])


def good(u: dict) -> bool:
    confidence = u.get("confidence")
    return (
        u.get("language") == "ar"
        and not u.get("doubt")
        and bool(u["text"].strip())
        and (confidence is None or confidence >= MIN_CONFIDENCE)
    )


def span(u: dict) -> tuple[float, float]:
    """What the words cover: the French end of an utterance was cut out of it, and is to be transcribed."""
    words = u.get("words")
    return (u["start"] + words[0][1], u["start"] + words[-1][2]) if words else (u["start"], u["end"])


def _mark(said: list[tuple[float, float]], count: int) -> np.ndarray:
    covered = np.zeros(count, bool)
    for start, end in said:
        covered[max(0, round((start - EDGE_S) / 0.03)) : max(0, round((end + EDGE_S) / 0.03))] = True
    return covered


def missing(voice: np.ndarray, kept: list[dict]) -> list[tuple[float, float]]:
    """Spans (s) that speak and that no kept utterance covers."""
    covered = _mark([span(u) for u in kept], len(voice))
    spans: list[list[int]] = []
    for i in np.flatnonzero(voice & ~covered):
        if spans and i - spans[-1][1] <= MERGE_S / 0.03 and not covered[spans[-1][1] : i].any():
            spans[-1][1] = int(i) + 1
        else:
            spans.append([int(i), int(i) + 1])
    out = []
    for a, b in spans:
        if voice[a:b].sum() * 0.03 < MIN_GAP_S:
            continue
        pad = round(EDGE_S / 0.03)  # covered[] already holds this margin around what is kept
        out.append((max(0, a - pad) * 0.03, min(len(voice), b + pad) * 0.03))
    return out


def segment(u: dict) -> dict:
    start, end = span(u)
    out = {"start": round(max(0.0, start), 2), "end": round(end, 2), "text": glossary.correct(u["text"])}
    words = [
        {"w": glossary.correct(w), "s": round(u["start"] + s, 2), "e": round(u["start"] + e, 2)}
        for w, s, e in u.get("words") or []
    ]
    if words:
        out["words"] = words
    if u.get("confidence") is not None:
        out["avg_logprob"] = u["confidence"]
    return {**out, "from": "live"}


def put_back(segments: list[dict], pieces: list[tuple[float, float, float]]) -> list[dict]:
    """Segments of the short file, on the time of the session. `pieces`: (start in the short file, start, end). A
    segment that runs over two pieces is cut between them."""
    out = []
    for seg in segments:
        words = seg.get("words") or []
        for at, start, end in pieces:
            stop, shift = at + end - start + SILENCE_S / 2, start - at
            low = at - SILENCE_S / 2
            if not words:
                if low <= (seg["start"] + seg["end"]) / 2 < stop:
                    a, b = max(start, seg["start"] + shift), min(end, seg["end"] + shift)
                    out.append({**seg, "start": round(a, 2), "end": round(max(a, b), 2)})
                continue
            mine = [w for w in words if low <= (w["s"] + w["e"]) / 2 < stop]
            if not mine:
                continue
            moved = [{**w, "s": round(w["s"] + shift, 2), "e": round(w["e"] + shift, 2)} for w in mine]
            whole = len(mine) == len(words)
            text = seg["text"] if whole else " ".join(w["w"] for w in mine)
            a = seg["start"] + shift if whole else moved[0]["s"]
            b = seg["end"] + shift if whole else moved[-1]["e"]
            out.append({**seg, "text": text, "words": moved, "start": round(max(start, a), 2), "end": round(b, 2)})
    return out


def _again(audio: np.ndarray, spans: list[tuple[float, float]], work: Path, again) -> dict:
    """The usual transcription of `spans`, put end to end, with its times on the session."""
    short, out_json = work / "draft_missing.wav", work / "draft_missing.json"
    pieces, parts, at = [], [], 0.0
    silence = np.zeros(round(SILENCE_S * RATE), np.int16)
    for a, b in spans:
        part = audio[round(a * RATE) : round(b * RATE)]
        pieces.append((at, a, b))
        parts += [part, silence]
        at += len(part) / RATE + SILENCE_S
    try:
        with wave.open(str(short), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(np.concatenate(parts).tobytes())
        res = again(str(short), str(out_json))
    finally:
        short.unlink(missing_ok=True)
        out_json.unlink(missing_ok=True)
    return {**res, "segments": put_back(res["segments"], pieces)}


def transcribe(said: list[dict], wav: str, work: Path, again, log=print) -> dict | None:
    """The transcript of `wav` from the draft `said`, or None when the draft is of no use.

    `again(wav, out_json)` is the usual transcription; it is given the pieces that need it."""
    if not said:
        return None
    began = time.monotonic()
    with wave.open(wav, "rb") as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), np.int16)
    voice = speech(audio)
    total = int(voice.sum())
    placed = align(said, audio)
    kept = [u for u in placed if good(u)]
    if not total or (voice & _mark([(u["start"], u["end"]) for u in placed], len(voice))).sum() < MIN_COVERED * total:
        log(_("live draft: covers too little of the session, everything is transcribed"))
        return None
    share = float((voice & _mark([span(u) for u in kept], len(voice))).sum() / total)
    if share < MIN_KEPT:
        log(_("live draft: nothing to gain from it, everything is transcribed"))
        return None
    spans = missing(voice, kept)
    redone = sum(b - a for a, b in spans)
    log(
        _(
            "live draft: {share:.0%} of the speech kept, {seconds:.0f} s to transcribe again in {count} pieces",
            share=share,
            seconds=redone,
            count=len(spans),
        )
    )
    segments, res = [segment(u) for u in kept], {}
    if spans:
        res = _again(audio, spans, work, again)
        segments += res["segments"]
        # a recogniser that meets both languages in one window may skip a whole passage: it gets a second hearing
        heard = [{"start": seg["start"], "end": seg["end"]} for seg in segments]
        left = [(a, b) for a, b in missing(voice, heard) if b - a >= MIN_LOST_S]
        if 0 < sum(b - a for a, b in left) < redone / 2:  # more than that: it does not follow this speaker at all
            log(_("live draft: {count} passages still without text, heard once more", count=len(left)))
            segments += _again(audio, left, work, again)["segments"]
            redone += sum(b - a for a, b in left)
    segments.sort(key=lambda seg: (seg["start"], seg["end"]))
    models = sorted({u.get("model") or u.get("engine") or "" for u in kept} - {""})
    language, probability = measure_language(segments, res.get("language", ""))
    return {
        **res,
        "model": " + ".join([*models, *([res["model"]] if res.get("model") else [])]),
        "language": language,
        "language_probability": probability,
        "duration": round(len(audio) / RATE, 2),
        "elapsed_s": round(time.monotonic() - began, 1),
        "segments": segments,
        "draft": {"kept": round(share, 3), "redone_s": round(redone, 1), "models": models},
    }
