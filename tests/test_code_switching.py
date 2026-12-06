"""Code-switching courses (French sentences, Arabic quotations): context prompt, chunking, guards.

Measured on a 60 min course by Mustapha Izhar alternating French and Arabic by short sentences:
no prompt and 25 min chunks gave phonetic French ("tournée de roulade"), French written in Arabic
letters, Arabic in Latin letters, and "tu peux pas sauter" x4. A fake OpenAI-compatible server plays
the provider; a replay engine plays it for the repair passes.
"""

import pytest
from conftest import _Handler, _reglage, _wav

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


def test_prompt_is_sent_by_default_and_not_with_arabic_forced(monkeypatch, serveur, tmp_path):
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


def test_forced_language_from_the_environment_is_sent_with_every_chunk(monkeypatch, serveur, tmp_path):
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
        {"start": 3.0, "end": 6.0, "text": " Allah subhanahu wa ta'ala, Inch'Allah. ", "no_speech_prob": 0.5},
        {"start": 6.0, "end": 9.0, "text": "Allah subhanahu wa ta'ala nous guide vers le bien."},
    ]
    kept = repair.without_hallucinations(segs, log=lambda *_: None, prompt=prompt)
    assert [s["start"] for s in kept] == [0.0, 6.0]
    # without a prompt, nothing is compared
    assert len(repair.without_hallucinations(segs, log=lambda *_: None)) == 3


REAL_SENTENCES = [
    "Le Prophète ﷺ a dit : « إنما الأعمال بالنيات »",  # start of the default prompt
    "Donc l'auteur dit dans le poème",  # middle of the default prompt
    "Voilà, d'accord ? Donc l'auteur dit dans le poème",
]


@pytest.mark.parametrize("text", REAL_SENTENCES)
def test_real_sentences_found_in_the_prompt_are_kept(text):
    seg = {"start": 0.0, "end": 4.0, "text": text, "avg_logprob": -0.2}
    assert not repair.echoes_prompt(text, R.CONTEXT_PROMPT, seg)
    assert repair.without_hallucinations([seg], log=lambda *_: None, prompt=R.CONTEXT_PROMPT) == [seg]


def test_the_prompt_recited_is_discarded():
    whole = {"start": 0.0, "end": 4.0, "text": R.CONTEXT_PROMPT, "avg_logprob": -0.2}
    assert repair.echoes_prompt(whole["text"], R.CONTEXT_PROMPT, whole)  # the whole prompt needs no other sign
    # its start, with a sign of hallucination: unsure, no speech, or the edge of a chunk
    start = REAL_SENTENCES[0]
    for sign in ({"avg_logprob": -1.1}, {"no_speech_prob": 0.4}, {"chunk_edge": True}):
        assert repair.echoes_prompt(start, R.CONTEXT_PROMPT, {"text": start, **sign})
    # a copy with a typo is still a copy
    assert repair.echoes_prompt(start.replace("Prophète", "prophete"), R.CONTEXT_PROMPT, {"chunk_edge": True})


def test_chunk_edges_are_marked_by_merge_and_cleaned_after_the_filter():
    payloads = [
        (
            0.0,
            {
                "segments": [
                    {"start": 0.0, "end": 2.0, "text": "a"},
                    {"start": 2.0, "end": 4.0, "text": "b"},
                    {"start": 4.0, "end": 6.0, "text": "c"},
                ]
            },
        )
    ]
    merged = R.merge(payloads)
    assert [bool(s.get("chunk_edge")) for s in merged] == [True, False, True]
    kept = repair.without_hallucinations(merged, log=lambda *_: None)
    assert not any("chunk_edge" in s for s in kept)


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


def _chain(texts, step=1.0, gap=0.0):
    out, t = [], 0.0
    for text in texts:
        out.append({"start": t, "end": t + step, "text": text})
        t += step + gap
    return out


@pytest.mark.parametrize(
    "text, count", [("سبحان الله", 3), ("سبحان الله", 7), ("الله أكبر", 5), ("آمين", 3), ("Allahu akbar", 6)]
)
def test_dhikr_takbir_and_amin_are_not_collapsed(text, count):
    segs = _chain([text] * count)
    assert repair.collapse_repeats(segs, log=lambda *_: None) == segs


def test_a_short_formula_looping_for_real_is_collapsed():
    segs = _chain(["سبحان الله"] * (repair.REPEAT_SHORT_RUN_MAX + 2))
    assert len(repair.collapse_repeats(segs, log=lambda *_: None)) == 1
    flagged = _chain(["سبحان الله سبحان الله سبحان الله"] * 4)
    for seg in flagged:
        seg["compression_ratio"] = 3.1  # the engine itself says it loops
    assert len(repair.collapse_repeats(flagged, log=lambda *_: None)) == 1


def test_repeats_separated_by_pauses_are_a_speaker_not_a_loop():
    segs = _chain(["Tu peux pas sauter."] * 5, gap=3.0)
    assert repair.collapse_repeats(segs, log=lambda *_: None) == segs


def test_the_copy_kept_extends_to_the_last_duplicate_and_the_log_names_the_first():
    segs = [{"start": 10.0 + i, "end": 11.0 + i, "text": "Tu peux pas sauter."} for i in range(5)]
    logs: list[str] = []
    kept = repair.collapse_repeats(segs, log=logs.append)
    assert len(kept) == 1 and (kept[0]["start"], kept[0]["end"]) == (10.0, 15.0)
    assert "10.0" in logs[0] and "x5" in logs[0]
    assert segs[0]["end"] == 11.0  # the input is not modified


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
        self.heard, self.answers, self.sent, self.chunks = heard, answers, [], []

    def chunk(self, start, end):
        self.chunks.append((round(start, 2), round(end, 2)))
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


def _near():
    """French speech just before: the retry is only for Arabic letters found next to French."""
    return {"start": 4.0, "end": 9.5, "text": "Donc voilà, on dit que tout est dans le monde.", "avg_logprob": -0.2}


def test_french_heard_by_the_engine_replaces_the_arabic_letters():
    seg = _arabic_over_french()
    engine = Replay({10.0: "fr"}, {10.0: [FRENCH_PIECE]})
    assert repair.recover_french(engine, [_near(), seg], log=lambda *_: None) == 1
    assert seg["text"].startswith("Tout ce qui touche") and seg["recovered"] == "fr"
    assert (seg["start"], seg["end"]) == (10.0, 16.0)  # the editing does not move
    assert engine.sent == [((10.0, 16.0), "fr")]


def test_a_real_arabic_quotation_is_not_touched():
    seg = _arabic_over_french()
    engine = Replay({10.0: "ar"}, {10.0: [FRENCH_PIECE]})
    assert repair.recover_french(engine, [_near(), seg], log=lambda *_: None) == 0
    assert seg["text"] == ARABIC_OVER_FRENCH["text"] and engine.sent == []


def test_an_engine_that_cannot_detect_the_language_changes_nothing():
    seg = _arabic_over_french()
    engine = Replay({}, {10.0: [FRENCH_PIECE]})
    assert repair.recover_french(engine, [_near(), seg], log=lambda *_: None) == 0 and "recovered" not in seg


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
    assert repair.recover_french(engine, [_near(), seg], log=lambda *_: None) == 0
    assert seg["text"] == ARABIC_OVER_FRENCH["text"]


def test_french_neighbours_in_the_range_are_never_rewritten():
    french = {"start": 16.5, "end": 20.0, "text": "Voilà, d'accord ?", "avg_logprob": -0.2}
    seg = _arabic_over_french()
    pieces = [FRENCH_PIECE, {"text": "Voilà, autre chose.", "avg_logprob": -0.2, "start": 6.5, "end": 10.0}]
    engine = Replay({10.0: "fr"}, {10.0: pieces})
    repair.recover_french(engine, [_near(), seg, french], log=lambda *_: None)
    assert french["text"] == "Voilà, d'accord ?"


def test_remote_engine_reads_the_language_the_provider_heard(monkeypatch, serveur, tmp_path):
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
        {10.0: [{"text": "Tout ce qui touche le musulman.", "avg_logprob": -0.2, "start": 0.0, "end": 6.0}]},
    )
    near = _near()
    segs = [near, first, echo]
    assert repair.recover_french(engine, segs, log=lambda *_: None) == 2
    assert segs == [near, first] and first["text"].startswith("Tout ce qui")


def test_nothing_is_removed_when_the_retry_is_refused():
    first = {"start": 10.0, "end": 14.0, "text": "كل ما كان يفعله المسلمين هو إزالة", "avg_logprob": -0.3}
    echo = {"start": 14.0, "end": 16.0, "text": "هذه الأمور كلها", "avg_logprob": -0.3}
    engine = Replay({10.0: "fr"}, {10.0: [{"text": "Tout ce qui", "avg_logprob": -1.5, "start": 0.0, "end": 3.5}]})
    segs = [_near(), first, echo]
    assert repair.recover_french(engine, segs, log=lambda *_: None) == 0 and len(segs) == 3


def test_a_neighbour_the_new_text_does_not_cover_is_not_removed():
    first = {"start": 10.0, "end": 14.0, "text": "كل ما كان يفعله المسلمين هو إزالة", "avg_logprob": -0.3}
    echo = {"start": 14.0, "end": 16.0, "text": "هذه الأمور كلها", "avg_logprob": -0.3}
    piece = {"text": "Tout ce qui touche le musulman.", "avg_logprob": -0.2, "start": 0.0, "end": 3.5}  # stops at 13.5
    engine = Replay({10.0: "fr"}, {10.0: [piece]})
    segs = [_near(), first, echo]
    assert repair.recover_french(engine, segs, log=lambda *_: None) == 1
    assert echo in segs and echo["text"] == "هذه الأمور كلها"


def test_a_correct_neighbour_ends_the_french_range():
    # correct French between two doubtful passages: the range never spans it
    before = _arabic_over_french()
    french = {"start": 16.0, "end": 20.0, "text": "Voilà, d'accord ? On continue donc.", "avg_logprob": -0.2}
    after = {"start": 20.0, "end": 26.0, "text": "كل ما كان يفعله المسلمين هو إزالة هذه", "avg_logprob": -0.3}
    engine = Replay({10.0: "fr", 20.0: "fr"}, {10.0: [FRENCH_PIECE], 20.0: [dict(FRENCH_PIECE)]})
    segs = [_near(), before, french, after]
    assert repair.recover_french(engine, segs, log=lambda *_: None) == 2
    assert engine.chunks == [(10.0, 16.0), (20.0, 26.0)]
    assert french["text"] == "Voilà, d'accord ? On continue donc."


def test_a_real_quotation_heard_as_french_is_refused_for_lack_of_french_words():
    seg = _arabic_over_french()
    phonetic = {"text": "tournée roulade abdallah ben ouaar", "avg_logprob": -0.35, "start": 0.0, "end": 6.0}
    engine = Replay({10.0: "fr"}, {10.0: [phonetic]})
    assert repair.recover_french(engine, [_near(), seg], log=lambda *_: None) == 0
    assert seg["text"] == ARABIC_OVER_FRENCH["text"]
    # a likelihood between the old and the new threshold is refused too
    shaky = {"text": "Tout ce qui touche le musulman.", "avg_logprob": -0.7, "start": 0.0, "end": 6.0}
    engine = Replay({10.0: "fr"}, {10.0: [shaky]})
    assert repair.recover_french(engine, [_near(), seg], log=lambda *_: None) == 0


def test_arabic_letters_far_from_any_french_cost_no_request():
    seg = _arabic_over_french()
    engine = Replay({10.0: "fr"}, {10.0: [FRENCH_PIECE]})
    assert repair.recover_french(engine, [seg], log=lambda *_: None) == 0 and engine.sent == []
    far = {**_near(), "start": 400.0, "end": 405.0}
    assert repair.recover_french(engine, [far, seg], log=lambda *_: None) == 0 and engine.sent == []


def test_french_ranges_are_bounded_by_the_maximum():
    segs = []
    for i in range(5):
        segs += [
            {**_near(), "start": 100.0 * i + 4, "end": 100.0 * i + 9.5},
            {"start": 100.0 * i + 10, "end": 100.0 * i + 16, "text": ARABIC_OVER_FRENCH["text"], "avg_logprob": -0.3},
        ]
    engine = Replay({}, {})  # detects nothing: only the number of listened ranges is counted
    repair.recover_french(engine, segs, log=lambda *_: None, max_ranges=3)
    assert len(engine.chunks) == 3
    engine = Replay({}, {})
    repair.recover_french(engine, segs, log=lambda *_: None)
    assert len(engine.chunks) == 5 <= repair.FRENCH_RETRY_MAX


def test_a_retry_that_recites_the_prompt_is_refused_by_every_pass():
    prompt = R.CONTEXT_PROMPT
    recital = {"text": prompt, "avg_logprob": -0.2, "start": 0.0, "end": 6.0}
    seg = _arabic_over_french()
    engine = Replay({10.0: "fr"}, {10.0: [recital]})
    assert repair.recover_french(engine, [_near(), seg], log=lambda *_: None, prompt=prompt) == 0
    loop = {"start": 10.0, "end": 16.0, "text": "al-kufr, al-kufr, al-kufr, al-kufr, al-kufr", "avg_logprob": -0.5}
    assert repair.redo_loops(Replay({}, {10.0: [recital]}), [loop], log=lambda *_: None, prompt=prompt) == 0
    assert "recovered" not in loop
    latin = {"start": 10.0, "end": 16.0, "text": "awaluhaa nafadu al-mashia'a ilaahi al-mutlaqa", "avg_logprob": -0.3}
    arabic = {"text": "أولاها نفاد المشيئة الإلهية المطلقة في كل شيء", "avg_logprob": -0.1, "start": 0.0, "end": 6.0}
    engine = Replay({10.0: "ar"}, {10.0: [arabic]})
    assert repair.recover_arabic(engine, [latin], log=lambda *_: None, prompt=arabic["text"]) == 0
    assert "recovered" not in latin


# ------------------------------------------------------------------ remote engine: detection, gate, quota


def _spoken(wav, text="x"):
    return {"language": "fr", "segments": [{"start": 0.0, "end": 4.0, "text": text, "avg_logprob": -0.2}]}


def test_remote_detection_listens_to_the_head_of_a_long_range_only(monkeypatch, serveur, tmp_path):
    _Handler.plan = [(200, {"language": "French", "segments": []})]
    _reglage(monkeypatch, serveur)
    wav = _wav(tmp_path / "a.wav", 100.0)
    engine = R.RemoteEngine(R.settings(), str(wav), R.CONTEXT_PROMPT, print, tmp_path)
    lengths = []
    real_cut = R.cut
    monkeypatch.setattr(
        R, "cut", lambda src, dst, start, length: lengths.append(length) or real_cut(src, dst, start, length)
    )
    chunk = engine.chunk(0.0, 90.0)
    assert engine.detect_language(chunk) == ("fr", 1.0)
    assert lengths == [90.0, R.DETECT_S]


def test_recover_arabic_still_runs_when_the_provider_hears_french(monkeypatch, serveur, tmp_path):
    """The provider detects French on a range dominated by French: it must not cancel the Arabic retry."""
    mixed = "al-talaq, haytu yaqul Allah عز و جل باذا عوذ بالله من الشيطان الرجيم"
    _Handler.plan = [
        (
            200,
            {
                "language": "French",
                "duration": 40.0,
                "segments": [
                    {
                        "start": 0.0,
                        "end": 8.0,
                        "text": " Face aux épreuves, le croyant garde espoir.",
                        "avg_logprob": -0.2,
                    },
                    {"start": 10.0, "end": 16.0, "text": mixed, "avg_logprob": -0.15},
                ],
            },
        ),
        (
            200,
            {
                "language": "ar",
                "segments": [
                    {
                        "start": 0.0,
                        "end": 6.0,
                        "text": "الطلاق حيث يقول الله عز وجل أعوذ بالله من الشيطان الرجيم",
                        "avg_logprob": -0.02,
                    }
                ],
            },
        ),
    ]
    _reglage(monkeypatch, serveur)
    wav = _wav(tmp_path / "a.wav", 40.0)
    res = R.transcribe(str(wav), str(tmp_path / "t.json"), log=lambda *_: None)
    assert res["arabic_recovered"] == 1
    assert res["segments"][1]["recovered"] == "ar"
    assert (
        b"\r\n\r\nar\r\n" in _Handler.seen[1]["body"]
    )  # the second request is the forced-Arabic retry, not a detection


def test_an_arabic_sermon_is_not_sent_the_french_prompt(monkeypatch, serveur, tmp_path):
    arabic = {
        "language": "Arabic",
        "segments": [{"start": 0.0, "end": 4.0, "text": "الحمد لله رب العالمين الرحمن الرحيم", "avg_logprob": -0.1}],
    }
    _Handler.plan = [(200, arabic)]
    _reglage(monkeypatch, serveur)
    wav = _wav(tmp_path / "a.wav", 5.0)
    res = R.transcribe(str(wav), str(tmp_path / "t.json"), log=lambda *_: None, arabic_retry=False)
    assert len(_Handler.seen) == 2  # sent with the sample, heard Arabic, sent again without it
    assert b'name="prompt"' in _Handler.seen[0]["body"] and b'name="prompt"' not in _Handler.seen[1]["body"]
    assert res["hotwords"] is False and res["language"] == "ar"


def test_a_forced_arabic_course_sends_no_prompt_at_all(monkeypatch, serveur, tmp_path):
    _Handler.plan = [(200, {"segments": []})]
    _reglage(monkeypatch, serveur)
    wav = _wav(tmp_path / "a.wav", 5.0)
    R.transcribe(str(wav), str(tmp_path / "t.json"), log=lambda *_: None, arabic_retry=False, language="ar")
    assert len(_Handler.seen) == 1 and b'name="prompt"' not in _Handler.seen[0]["body"]


def test_a_french_chunk_costs_no_extra_request(monkeypatch, serveur, tmp_path):
    _Handler.plan = [(200, _spoken(None, "Bonjour tout le monde, nous allons voir un hadith."))]
    _reglage(monkeypatch, serveur)
    wav = _wav(tmp_path / "a.wav", 5.0)
    R.transcribe(str(wav), str(tmp_path / "t.json"), log=lambda *_: None, arabic_retry=False)
    assert len(_Handler.seen) == 1 and b'name="prompt"' in _Handler.seen[0]["body"]


def test_the_gate_follows_the_course_chunk_by_chunk(monkeypatch, serveur, tmp_path):
    monkeypatch.setenv("SADA_TRANSCRIPTION_CHUNK_S", "10")
    ar = {"segments": [{"start": 0.0, "end": 4.0, "text": "الحمد لله رب العالمين الرحمن الرحيم", "avg_logprob": -0.1}]}
    fr = _spoken(None, "Bonjour tout le monde, nous allons voir un hadith.")
    # chunk 1 Arabic (sent twice), chunk 2 sent without the sample, heard French, sent again with it
    _Handler.plan = [(200, ar), (200, ar), (200, fr), (200, fr)]
    _reglage(monkeypatch, serveur)
    wav = _wav(tmp_path / "a.wav", 15.0)
    R.transcribe(str(wav), str(tmp_path / "t.json"), log=lambda *_: None, arabic_retry=False)
    has = [b'name="prompt"' in call["body"] for call in _Handler.seen]
    assert has == [True, False, False, True]


def _strict_flag(monkeypatch, serveur, tmp_path, **options):
    seen = {}
    monkeypatch.setattr(R.repair, "recover_arabic", lambda engine, segs, **kw: seen.update(kw) or 0)
    monkeypatch.setattr(R.repair, "recover_french", lambda engine, segs, **kw: 0)
    monkeypatch.setattr(R.repair, "redo_loops", lambda engine, segs, **kw: 0)
    _reglage(monkeypatch, serveur)
    _Handler.plan = [(200, _spoken(None, "Bonjour tout le monde, nous allons voir un hadith."))]
    wav = _wav(tmp_path / "a.wav", 5.0)
    R.transcribe(str(wav), str(tmp_path / "t.json"), log=lambda *_: None, **options)
    return seen


def test_strict_applies_to_the_default_prompt_of_a_non_arabic_course_only(monkeypatch, serveur, tmp_path):
    assert _strict_flag(monkeypatch, serveur, tmp_path)["strict"] is True
    assert _strict_flag(monkeypatch, serveur, tmp_path, hotwords="tawba, taqwa")["strict"] is False  # a caller's prompt
    assert _strict_flag(monkeypatch, serveur, tmp_path, language="ar")["strict"] is False
    monkeypatch.setenv("SADA_REMOTE_CONTEXT_PROMPT", "off")
    assert _strict_flag(monkeypatch, serveur, tmp_path)["strict"] is False  # no prompt, nothing forces Arabic letters


def test_a_rate_limit_during_the_retries_stops_them_and_keeps_the_transcription(monkeypatch, serveur, tmp_path):
    monkeypatch.setattr(R.time, "sleep", lambda _s: None)
    loops = [
        {
            "start": 10.0 * i,
            "end": 10.0 * i + 4,
            "text": "al-kufr, al-kufr, al-kufr, al-kufr, al-kufr",
            "avg_logprob": -0.5,
        }
        for i in range(1, 4)
    ]
    main = {
        "language": "fr",
        "duration": 40.0,
        "segments": [{"start": 0.0, "end": 4.0, "text": "Bonjour tout le monde.", "avg_logprob": -0.2}, *loops],
    }
    _Handler.plan = [(200, main), (429, {"error": {"message": "rate limit"}})]
    _reglage(monkeypatch, serveur)
    wav = _wav(tmp_path / "a.wav", 40.0)
    logs: list[str] = []
    res = R.transcribe(str(wav), str(tmp_path / "t.json"), log=logs.append)
    assert len(res["segments"]) == 4 and res["loops_redone"] == 0
    assert len(_Handler.seen) == 1 + R.MAX_ATTEMPTS  # one exhausted series, then nothing more is sent
    assert any("429" in line for line in logs)


def test_a_rate_limit_on_the_main_chunks_still_fails_the_session(monkeypatch, serveur, tmp_path):
    monkeypatch.setattr(R.time, "sleep", lambda _s: None)
    _Handler.plan = [(429, {"error": {"message": "rate limit"}})]
    _reglage(monkeypatch, serveur)
    wav = _wav(tmp_path / "a.wav", 5.0)
    with pytest.raises(R.TranscriptionError) as error:
        R.transcribe(str(wav), str(tmp_path / "t.json"), log=lambda *_: None)
    assert error.value.status == 429


# ------------------------------------------------------------------ settings, cuts


def test_invalid_environment_is_reported(monkeypatch, serveur, tmp_path):
    monkeypatch.setenv("SADA_TRANSCRIPTION_LANGUAGE", "klingon")
    monkeypatch.setenv("SADA_TRANSCRIPTION_CHUNK_S", "-30")
    _Handler.plan = [(200, {"segments": []})]
    _reglage(monkeypatch, serveur)
    wav = _wav(tmp_path / "a.wav", 5.0)
    logs: list[str] = []
    R.transcribe(str(wav), str(tmp_path / "t.json"), log=logs.append, arabic_retry=False)
    assert any("SADA_TRANSCRIPTION_LANGUAGE=klingon" in line for line in logs)
    assert any("SADA_TRANSCRIPTION_CHUNK_S=-30" in line for line in logs)
    assert R.chunk_seconds() == R.MAX_CHUNK_S


def test_valid_environment_is_not_reported(monkeypatch, serveur, tmp_path):
    monkeypatch.setenv("SADA_TRANSCRIPTION_LANGUAGE", "fr")
    monkeypatch.setenv("SADA_TRANSCRIPTION_CHUNK_S", "120")
    _Handler.plan = [(200, {"segments": []})]
    _reglage(monkeypatch, serveur)
    wav = _wav(tmp_path / "a.wav", 5.0)
    logs: list[str] = []
    R.transcribe(str(wav), str(tmp_path / "t.json"), log=logs.append, arabic_retry=False)
    assert not any("SADA_TRANSCRIPTION" in line for line in logs)


def test_the_nominal_cut_is_logged_when_pauses_cannot_be_measured(monkeypatch, serveur, tmp_path):
    monkeypatch.setenv("SADA_TRANSCRIPTION_CHUNK_S", "10")
    monkeypatch.setattr(R, "silence_ranges", lambda *a, **k: None)
    _Handler.plan = [(200, {"segments": []})]
    _reglage(monkeypatch, serveur)
    wav = _wav(tmp_path / "a.wav", 15.0)
    logs: list[str] = []
    R.transcribe(str(wav), str(tmp_path / "t.json"), log=logs.append, arabic_retry=False)
    assert any("nominal length" in line or "longueur nominale" in line for line in logs)


def test_merge_removes_the_overlap_of_chunks_cut_on_pauses(monkeypatch):
    monkeypatch.setenv("SADA_TRANSCRIPTION_CHUNK_S", "60")
    plan = R.chunk_plan(150.0, pauses=[(50.0, 51.0)])
    (start0, length0), (start1, _length1) = plan[0], plan[1]
    assert start1 < start0 + length0  # the overlap is centred on the pause
    words = [("Donc", 47.0), ("le", 48.0), ("Prophète", 49.0), ("a", 50.2), ("dit", 51.2), ("voilà", 52.0)]

    def payload(offset, kept):
        spoken = [{"word": w, "start": t - offset, "end": t - offset + 0.5} for w, t in words if kept(t)]
        text = " ".join(w["word"] for w in spoken)
        return {"segments": [{"start": spoken[0]["start"], "end": spoken[-1]["end"], "text": text, "words": spoken}]}

    merged = R.merge(
        [(start0, payload(start0, lambda t: t < start0 + length0)), (start1, payload(start1, lambda t: t >= start1))]
    )
    spoken = " ".join(seg["text"] for seg in merged).split()
    assert spoken.count("Prophète") == 1 and spoken.count("dit") == 1
    assert all(a["end"] <= b["end"] for a, b in zip(merged, merged[1:], strict=False))
