"""Speech recognition on this machine, on the CPU, one utterance at a time.

The default is an Arabic CTC model run by sherpa-onnx. A CTranslate2 Whisper model may be configured instead: it also
hears French, for much more work. Whisper listens through a 30 s window whatever the length of the speech, and that costs nearly all the time of a
short utterance. The window is cut to `WINDOW_S`: same text on the sermons it was measured on, for half the work.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .segmenter import RATE, Utterance

WINDOW_S = 15
LANGUAGES = ("ar", "fr")
#: Below this share of Arabic + French, the utterance is neither (or is not speech): nothing is shown. It is low on
#: purpose: slow, chanted Arabic is regularly scored as English first, with 0.15 to 0.4 left for Arabic.
MIN_LANGUAGE = 0.12
#: French heard by the small model: on real sermons Arabic never went above 0.05, and French is above 0.95.
MIN_FRENCH = 0.6
MAX_TOKENS = 160


@dataclass(frozen=True)
class Heard:
    text: str
    language: str  # "ar" | "fr"
    logprob: float = 0.0
    no_speech: float = 0.0


class ArabicRecogniser:
    """A NeMo CTC model through sherpa-onnx. It only knows Arabic."""

    def __init__(self, folder: Path, threads: int):
        import sherpa_onnx

        from .models import nemo_ctc

        self.model = sherpa_onnx.OfflineRecognizer.from_nemo_ctc(
            str(nemo_ctc(folder)), str(folder / "vocab.txt"), num_threads=threads
        )

    def recognise(self, utterance: Utterance) -> Heard | None:
        stream = self.model.create_stream()
        stream.accept_waveform(RATE, np.frombuffer(utterance.pcm, np.int16).astype(np.float32) / 32768.0)
        self.model.decode_stream(stream)
        text = stream.result.text.strip()
        return Heard(text, "ar") if text else None


class WhisperRecogniser:
    def __init__(self, folder: Path, threads: int):
        from faster_whisper import WhisperModel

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
        return Heard(text, language, float(result.scores[0]), float(result.no_speech_prob)) if text else None


class BilingualRecogniser:
    """The Arabic model, unless what is said is French. `french` is loaded the first time it is needed."""

    def __init__(self, arabic, ears, french):
        self.arabic, self.ears, self._load, self._french = arabic, ears, french, None

    def recognise(self, utterance: Utterance) -> Heard | None:
        if self.ears.languages(utterance).get("fr", 0.0) < MIN_FRENCH:
            return self.arabic.recognise(utterance)
        if self._french is None:
            self._french = self._load()
        heard = self._french.recognise(utterance)
        return heard if heard is not None and heard.language == "fr" else None
