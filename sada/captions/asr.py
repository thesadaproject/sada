"""Speech recognition on this machine, on the CPU, one utterance at a time.

The default is an Arabic CTC model run by sherpa-onnx. A CTranslate2 Whisper model may be configured instead: it also
hears French, for much more work. Whisper listens through a 30 s window whatever the length of the speech, and that
costs nearly all the time of a short utterance. The window is cut to `WINDOW_S`: same text on the sermons it was measured on, for half the work.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from .segmenter import RATE, Utterance

WINDOW_S = 15
LANGUAGES = ("ar", "fr")
#: Below this share of Arabic + French, the utterance is neither (or is not speech): nothing is shown. It is low on
#: purpose: slow, chanted Arabic is regularly scored as English first, with 0.15 to 0.4 left for Arabic.
MIN_LANGUAGE = 0.12
#: Share of French, heard by the smallest model, below which an utterance is Arabic. On an hour of a khutba given in
#: both languages, plain Arabic stays below it and plain French is above 0.9; what stands between is a sentence that
#: mixes them (a French sentence around an Arabic formula), often scored as Arabic: the better model decides there.
MIN_FRENCH = 0.045
#: Share of Arabic below which the Arabic model may be writing down a noise ("company…" for a chanted call to prayer).
MIN_ARABIC = 0.6
MIN_MIXED_LOGPROB = -0.42  # both languages in one utterance, and neither model follows it
EDGE_S = 3.5  # looked at on their own: a speaker changes language without a pause
MIN_FRENCH_EDGE = 0.6
MAX_TOKENS = 160


@dataclass(frozen=True)
class Heard:
    text: str
    language: str  # "ar" | "fr"
    logprob: float = 0.0
    no_speech: float = 0.0
    sure: bool = True  # False: it does not sound like Arabic speech (a chanted call to prayer, an echo, a noise)
    # for the draft kept for after the live (draft.py): (word, start, end) from the start of the utterance, loudness
    words: tuple[tuple[str, float, float], ...] = ()
    levels: tuple[int, ...] = ()
    model: str = ""


def words_of(tokens: list[str], times: list[float], seconds: float) -> tuple[tuple[str, float, float], ...]:
    """Words with their times, from the pieces of a CTC model (a piece that opens a word starts with a space)."""
    words: list[list] = []
    for token, at in zip(tokens, times, strict=False):
        if token.startswith((" ", "\u2581")) or not words:
            words.append([token.strip(" \u2581"), at, at])
        else:
            words[-1][0] += token
        words[-1][2] = at
    ends = [w[1] for w in words[1:]] + [seconds]
    return tuple((w, s, min(e + 0.25, end)) for (w, s, e), end in zip(words, ends, strict=True) if w)


class ArabicRecogniser:
    """A NeMo CTC model through sherpa-onnx. It only knows Arabic."""

    def __init__(self, folder: Path, threads: int):
        import sherpa_onnx

        from .models import nemo_ctc

        self.name = folder.name
        self.model = sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
            str(nemo_ctc(folder)), str(folder / "vocab.txt"), num_threads=threads
        )

    def recognise(self, utterance: Utterance) -> Heard | None:
        stream = self.model.create_stream()
        stream.accept_waveform(RATE, np.frombuffer(utterance.pcm, np.int16).astype(np.float32) / 32768.0)
        self.model.decode_stream(stream)
        result = stream.result
        text = result.text.strip()
        words = words_of(result.tokens, result.timestamps, utterance.seconds)
        return Heard(text, "ar", words=words, model=self.name) if text else None


class WhisperRecogniser:
    def __init__(self, folder: Path, threads: int):
        from faster_whisper import WhisperModel

        self.name = folder.name
        self.model = WhisperModel(str(folder), device="cpu", compute_type="int8", cpu_threads=threads, num_workers=1)

    def _listen(self, utterance: Utterance):
        """(encoded sound, probability of each language)."""
        import ctranslate2
        from faster_whisper.audio import pad_or_trim

        audio = np.frombuffer(utterance.pcm, np.int16).astype(np.float32) / 32768.0
        extract = self.model.feature_extractor
        features = pad_or_trim(extract(audio), WINDOW_S * RATE // extract.hop_length)
        encoded = self.model.model.encode(ctranslate2.StorageView.from_array(np.ascontiguousarray(features[None])))
        return encoded, {token[2:-2]: prob for token, prob in self.model.model.detect_language(encoded)[0]}

    def languages(self, utterance: Utterance) -> dict[str, float]:
        return self._listen(utterance)[1]

    def recognise(self, utterance: Utterance) -> Heard | None:
        from faster_whisper.tokenizer import Tokenizer

        encoded, heard = self._listen(utterance)
        if sum(heard.get(code, 0.0) for code in LANGUAGES) < MIN_LANGUAGE:
            return None
        language = max(LANGUAGES, key=lambda code: heard.get(code, 0.0))
        tokenizer = Tokenizer(self.model.hf_tokenizer, True, task="transcribe", language=language)
        result = self.model.model.generate(
            encoded,
            [[*tokenizer.sot_sequence, tokenizer.no_timestamps]],
            beam_size=1,
            max_length=MAX_TOKENS,
            no_repeat_ngram_size=0,
            return_scores=True,
            return_no_speech_prob=True,
        )[0]
        text = tokenizer.decode(result.sequences_ids[0]).strip()
        if not text:
            return None
        return Heard(text, language, float(result.scores[0]), float(result.no_speech_prob), model=self.name)


class BilingualRecogniser:
    """The Arabic model, unless French is heard: it would write French in Arabic letters, words that mean nothing.
    `french` is loaded the first time it is needed."""

    def __init__(self, arabic, ears, french):
        self.arabic, self.ears, self._load, self._french = arabic, ears, french, None

    def recognise(self, utterance: Utterance) -> Heard | None:
        spoken = self.ears.languages(utterance)
        if spoken.get("fr", 0.0) < MIN_FRENCH:
            arabic = self._without_french_edges(utterance)
            heard = self.arabic.recognise(arabic) if arabic is not None else None
            if heard is None:
                return None
            late = arabic.start - utterance.start
            words = tuple((w, s + late, e + late) for w, s, e in heard.words) if late else heard.words
            return replace(heard, words=words, sure=spoken.get("ar", 0.0) >= MIN_ARABIC)
        if self._french is None:
            self._french = self._load()
        heard = self._french.recognise(utterance)
        if heard is None or heard.language == "fr":
            return heard
        return self.arabic.recognise(utterance) if heard.logprob >= MIN_MIXED_LOGPROB else None

    def _without_french_edges(self, utterance: Utterance) -> Utterance | None:
        """The utterance less its first or last seconds when they are French. The words lost there are lost: they
        would be nonsense."""
        if utterance.seconds < 2 * EDGE_S:
            return utterance
        size = round(EDGE_S * RATE) * 2
        head = Utterance(utterance.pcm[:size], utterance.start, utterance.start + EDGE_S)
        tail = Utterance(utterance.pcm[-size:], utterance.end - EDGE_S, utterance.end)
        first, last = (self.ears.languages(edge).get("fr", 0.0) >= MIN_FRENCH_EDGE for edge in (head, tail))
        if first and last:
            return None
        if first:
            return Utterance(utterance.pcm[size:], head.end, utterance.end)
        return Utterance(utterance.pcm[:-size], utterance.start, tail.start) if last else utterance
