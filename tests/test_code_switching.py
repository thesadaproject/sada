"""Code-switching courses (French sentences, Arabic quotations): context prompt, chunking, guards.

Measured on a 60 min course by Mustapha Izhar alternating French and Arabic by short sentences:
no prompt and 25 min chunks gave phonetic French ("tournée de roulade"), French written in Arabic
letters, Arabic in Latin letters, and "tu peux pas sauter" x4. A fake OpenAI-compatible server plays
the provider; a replay engine plays it for the repair passes.
"""

import pytest
from test_transcription_distante import _Handler, _reglage, _wav, serveur  # noqa: F401 — shared fixtures

from sada.pipeline import remote as R
from sada.pipeline import repair

pytest.importorskip("fastapi")


# ------------------------------------------------------------------ context prompt


def test_context_prompt_default_is_a_french_sample_with_arabic(monkeypatch):
    monkeypatch.delenv("SADA_REMOTE_CONTEXT_PROMPT", raising=False)
    monkeypatch.delenv("SADA_REMOTE_GLOSSARY_PROMPT", raising=False)
    prompt = R.default_prompt()
    assert prompt == R.CONTEXT_PROMPT
    assert "Allah" in prompt and any("\u0600" <= c <= "\u06ff" for c in prompt)
    assert R.estimate_tokens(prompt) <= R.PROMPT_MAX_TOKENS


@pytest.mark.parametrize("value", ["off", "OFF", "0", "false", "non"])
def test_context_prompt_can_be_turned_off(monkeypatch, value):
    monkeypatch.setenv("SADA_REMOTE_CONTEXT_PROMPT", value)
    assert R.context_prompt() == ""


def test_context_prompt_can_be_replaced(monkeypatch):
    monkeypatch.setenv("SADA_REMOTE_CONTEXT_PROMPT", "Explication de la Lamiyyah, par un enseignant.")
    assert R.default_prompt() == "Explication de la Lamiyyah, par un enseignant."


def test_prompt_is_sent_by_default_and_not_with_arabic_forced(monkeypatch, serveur, tmp_path):  # noqa: F811
    monkeypatch.delenv("SADA_REMOTE_CONTEXT_PROMPT", raising=False)
    _Handler.plan = [(200, {"language": "fr", "segments": []})]
    _reglage(monkeypatch, serveur)
    wav = _wav(tmp_path / "a.wav", 5.0)
    R.transcribe(str(wav), str(tmp_path / "t.json"), log=lambda *_: None, arabic_retry=False)
    assert b"Inch'Allah" in _Handler.seen[0]["body"]
    engine = R.RemoteEngine(R.settings(), str(wav), R.CONTEXT_PROMPT, print, tmp_path)
    chunk = R.cut(str(wav), tmp_path / "x.mp3", 0.0, 2.0)
    _Handler.seen.clear()
    engine.transcribe(chunk, language="ar")
    assert b'name="prompt"' not in _Handler.seen[0]["body"]
    engine.transcribe(chunk, language="fr")
    assert b'name="prompt"' in _Handler.seen[1]["body"]


def test_forced_language_from_the_environment_is_sent_with_every_chunk(monkeypatch, serveur, tmp_path):  # noqa: F811
    monkeypatch.setenv("SADA_TRANSCRIPTION_LANGUAGE", "fr")
    monkeypatch.setenv("SADA_TRANSCRIPTION_CHUNK_S", "10")
    _Handler.plan = [(200, {"segments": []})]
    _reglage(monkeypatch, serveur)
    wav = _wav(tmp_path / "a.wav", 15.0)
    R.transcribe(str(wav), str(tmp_path / "t.json"), log=lambda *_: None, arabic_retry=False)
    assert len(_Handler.seen) == 2
    assert all(b"\r\n\r\nfr\r\n" in call["body"] for call in _Handler.seen)


# ------------------------------------------------------------------ chunking on pauses


def test_chunk_length_follows_the_environment(monkeypatch):
    monkeypatch.setenv("SADA_TRANSCRIPTION_CHUNK_S", "60")
    assert R.chunk_seconds() == 60.0
    monkeypatch.setenv("SADA_TRANSCRIPTION_CHUNK_S", "nonsense")
    assert R.chunk_seconds() == R.MAX_CHUNK_S
    monkeypatch.delenv("SADA_TRANSCRIPTION_CHUNK_S")
    assert R.chunk_seconds() == R.MAX_CHUNK_S


def test_cuts_slide_back_into_the_longest_pause(monkeypatch):
    monkeypatch.setenv("SADA_TRANSCRIPTION_CHUNK_S", "60")
    # nominal cut at 59 s; two pauses in the 20 s window before it, the longer one wins
    pauses = [(45.0, 45.5), (50.0, 51.0), (58.9, 59.0), (120.0, 121.0)]
    plan = R.chunk_plan(150.0, pauses=pauses)
    assert plan[0][0] == 0.0
    first_end = plan[0][0] + plan[0][1]
    assert first_end == pytest.approx(50.5 + R.OVERLAP_S / 2)  # middle of the 1 s pause, plus half the overlap
    assert plan[1][0] == pytest.approx(50.5 - R.OVERLAP_S / 2)  # overlap centred on the pause
    assert all(length <= 60.0 + 1e-6 for _start, length in plan)
    # no gap, last chunk reaches the end
    for (a, la), (b, _lb) in zip(plan, plan[1:], strict=False):
        assert b <= a + la
    assert plan[-1][0] + plan[-1][1] == pytest.approx(150.0)


def test_without_pauses_the_plan_is_unchanged(monkeypatch):
    monkeypatch.setenv("SADA_TRANSCRIPTION_CHUNK_S", "60")
    assert R.chunk_plan(150.0) == R.chunk_plan(150.0, pauses=[])
    assert R.chunk_plan(150.0)[1][0] == pytest.approx(60.0 - R.OVERLAP_S)


def test_a_pause_too_close_to_the_start_is_ignored(monkeypatch):
    monkeypatch.setenv("SADA_TRANSCRIPTION_CHUNK_S", "30")
    plan = R.chunk_plan(100.0, pauses=[(0.5, 1.0)])  # would make a chunk shorter than the overlap
    assert plan[0][1] == pytest.approx(30.0)


# ------------------------------------------------------------------ guards


def test_a_segment_copying_the_prompt_is_discarded():
    prompt = "Le Prophète a dit. Voilà, d'accord ? Allah subhanahu wa ta'ala, Inch'Allah."
    segs = [
        {"start": 0.0, "end": 3.0, "text": "Allah subhanahu wa ta'ala"},  # short: said for real all the time
        {"start": 3.0, "end": 6.0, "text": " Allah subhanahu wa ta'ala, Inch'Allah. "},
        {"start": 6.0, "end": 9.0, "text": "Allah subhanahu wa ta'ala nous guide vers le bien."},
    ]
    kept = repair.without_hallucinations(segs, log=lambda *_: None, prompt=prompt)
    assert [s["start"] for s in kept] == [0.0, 6.0]
    # without a prompt, nothing is compared
    assert len(repair.without_hallucinations(segs, log=lambda *_: None)) == 3


def test_a_sentence_repeated_three_times_in_a_row_keeps_one_copy():
    def seg(start, text):
        return {"start": float(start), "end": start + 1.0, "text": text}

    segs = [seg(0, "Là, il y a un péché"), *[seg(i, "Tu peux pas sauter.") for i in range(1, 5)], seg(5, "Merci")]
    logs: list[str] = []
    kept = repair.collapse_repeats(segs, log=logs.append)
    assert [s["text"] for s in kept] == ["Là, il y a un péché", "Tu peux pas sauter.", "Merci"]
    assert len(logs) == 1 and "x4" in logs[0]


def test_a_sentence_said_twice_is_left_alone():
    segs = [{"start": float(i), "end": i + 1.0, "text": "Tu peux pas sauter."} for i in range(2)]
    assert repair.collapse_repeats(segs, log=lambda *_: None) == segs


def test_a_lone_word_looping_is_collapsed():
    segs = [{"start": float(i), "end": i + 0.5, "text": "et"} for i in range(40)]
    assert len(repair.collapse_repeats(segs, log=lambda *_: None)) == 1


def test_strict_mode_keeps_only_latin_letter_arabic_as_candidate():
    shaky_french = {"start": 0.0, "end": 6.0, "text": "tournée de roulade tous ont péris", "avg_logprob": -0.9}
    translit = {"start": 0.0, "end": 6.0, "text": "awaluhaa nafadu al-mashia'a ilaahi al-mutlaqa", "avg_logprob": -0.3}
    assert repair._candidate(shaky_french, arabic_sermon=False)  # broad: a low likelihood is suspect
    assert not repair._candidate(shaky_french, arabic_sermon=False, strict=True)
    assert repair._candidate(translit, arabic_sermon=False, strict=True)


# ------------------------------------------------------------------ provider text rebuilt from words


def test_a_mutilated_segment_text_is_rebuilt_from_its_words():
    words = [{"w": w, "s": i * 0.5, "e": i * 0.5 + 0.4} for i, w in enumerate(["est-ce", "qu'il", "te", "le", "fait"])]
    assert R._text_from_words("est qu te le fait", words) == "est-ce qu'il te le fait"
    assert R._text_from_words("est-ce qu'il te le fait", words) == "est-ce qu'il te le fait"
    assert R._text_from_words("", []) == ""
    assert R._text_from_words("sans mots", []) == "sans mots"


# ------------------------------------------------------------------ French over Arabic letters


class Replay:
    """Replay engine: `heard` maps a range start to the detected language, `answers` to the pieces."""

    def __init__(self, heard, answers):
        self.heard, self.answers, self.sent = heard, answers, []

    def chunk(self, start, end):
        return (round(start, 2), round(end, 2))

    def transcribe(self, chunk, *, language=None, temperatures=(0.0,), compression_ratio_threshold=None):
        self.sent.append((chunk, language))
        return [dict(p) for p in self.answers.get(chunk[0], [])]

    def detect_language(self, chunk):
        code = self.heard.get(chunk[0])
        return (code, 1.0) if code else None

    def silent(self, start, end):
        return False


ARABIC_OVER_FRENCH = {
    "start": 10.0,
    "end": 16.0,
    "text": "كل ما كان يفعله المسلمين هو إزالة هذه الأمور",
    "avg_logprob": -0.28,  # confident: the score alone cannot tell
}
FRENCH_PIECE = {
    "text": "Tout ce qui touche le musulman est une purification.",
    "avg_logprob": -0.2,
    "start": 0.0,
    "end": 6.0,
}


def _arabic_over_french():
    return dict(ARABIC_OVER_FRENCH)


def test_french_heard_by_the_engine_replaces_the_arabic_letters():
    seg = _arabic_over_french()
    engine = Replay({10.0: "fr"}, {10.0: [FRENCH_PIECE]})
    assert repair.recover_french(engine, [seg], log=lambda *_: None) == 1
    assert seg["text"].startswith("Tout ce qui touche") and seg["recovered"] == "fr"
    assert (seg["start"], seg["end"]) == (10.0, 16.0)  # the editing does not move
    assert engine.sent == [((10.0, 16.0), "fr")]


def test_a_real_arabic_quotation_is_not_touched():
    seg = _arabic_over_french()
    engine = Replay({10.0: "ar"}, {10.0: [FRENCH_PIECE]})
    assert repair.recover_french(engine, [seg], log=lambda *_: None) == 0
    assert seg["text"] == ARABIC_OVER_FRENCH["text"] and engine.sent == []


def test_an_engine_that_cannot_detect_the_language_changes_nothing():
    seg = _arabic_over_french()
    engine = Replay({}, {10.0: [FRENCH_PIECE]})
    assert repair.recover_french(engine, [seg], log=lambda *_: None) == 0 and "recovered" not in seg


@pytest.mark.parametrize(
    "piece",
    [
        {"text": "كل ما يفعله المسلمين", "avg_logprob": -0.2, "start": 0.0, "end": 6.0},  # still Arabic
        {"text": "Tout ce qui touche", "avg_logprob": -1.4, "start": 0.0, "end": 6.0},  # not likely enough
        {
            "text": "awaluhaa nafadu al-mashia'a ilaahi al-mutlaqa",
            "avg_logprob": -0.3,
            "start": 0.0,
            "end": 6.0,
        },  # Latin Arabic
        {"text": "Sous-titres réalisés par amara.org", "avg_logprob": -0.1, "start": 0.0, "end": 6.0},  # invented
    ],
)
def test_a_bad_french_retry_is_refused(piece):
    seg = _arabic_over_french()
    engine = Replay({10.0: "fr"}, {10.0: [piece]})
    assert repair.recover_french(engine, [seg], log=lambda *_: None) == 0
    assert seg["text"] == ARABIC_OVER_FRENCH["text"]


def test_french_neighbours_in_the_range_are_never_rewritten():
    french = {"start": 16.5, "end": 20.0, "text": "Voilà, d'accord ?", "avg_logprob": -0.2}
    seg = _arabic_over_french()
    pieces = [FRENCH_PIECE, {"text": "Voilà, autre chose.", "avg_logprob": -0.2, "start": 6.5, "end": 10.0}]
    engine = Replay({10.0: "fr"}, {10.0: pieces})
    repair.recover_french(engine, [seg, french], log=lambda *_: None)
    assert french["text"] == "Voilà, d'accord ?"


def test_remote_engine_reads_the_language_the_provider_heard(monkeypatch, serveur, tmp_path):  # noqa: F811
    _Handler.plan = [(200, {"language": "French", "segments": []}), (200, {"segments": []})]
    _reglage(monkeypatch, serveur)
    wav = _wav(tmp_path / "a.wav", 3.0)
    engine = R.RemoteEngine(R.settings(), str(wav), R.CONTEXT_PROMPT, print, tmp_path)
    chunk = R.cut(str(wav), tmp_path / "x.mp3", 0.0, 2.0)
    assert engine.detect_language(chunk) == ("fr", 1.0)
    assert b'name="prompt"' not in _Handler.seen[0]["body"]  # a prompt would bias the detection
    assert engine.detect_language(chunk) is None  # no language in the answer: unknown


def test_an_arabic_duplicate_of_recovered_french_is_removed():
    # the engine wrote the same French speech twice in Arabic letters; the retry covers both
    first = {"start": 10.0, "end": 14.0, "text": "كل ما كان يفعله المسلمين هو إزالة", "avg_logprob": -0.3}
    echo = {"start": 14.0, "end": 16.0, "text": "هذه الأمور كلها", "avg_logprob": -0.3}
    engine = Replay(
        {10.0: "fr"},
        {10.0: [{"text": "Tout ce qui touche le musulman.", "avg_logprob": -0.2, "start": 0.0, "end": 3.5}]},
    )
    segs = [first, echo]
    assert repair.recover_french(engine, segs, log=lambda *_: None) == 2
    assert segs == [first] and first["text"].startswith("Tout ce qui")


def test_nothing_is_removed_when_the_retry_is_refused():
    first = {"start": 10.0, "end": 14.0, "text": "كل ما كان يفعله المسلمين هو إزالة", "avg_logprob": -0.3}
    echo = {"start": 14.0, "end": 16.0, "text": "هذه الأمور كلها", "avg_logprob": -0.3}
    engine = Replay({10.0: "fr"}, {10.0: [{"text": "Tout ce qui", "avg_logprob": -1.5, "start": 0.0, "end": 3.5}]})
    segs = [first, echo]
    assert repair.recover_french(engine, segs, log=lambda *_: None) == 0 and len(segs) == 2
