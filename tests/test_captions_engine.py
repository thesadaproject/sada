"""Live captions on the orchestrator's side: cutting the speech, dropping what is late, verses, the process."""

from __future__ import annotations

import numpy as np
import pytest
from test_recitation import SAMPLE_VERSES

from sada.captions import asr, meaning, models, segmenter, settings, supervisor, worker
from sada.captions.asr import Heard
from sada.captions.meaning import Meaning, Quran
from sada.captions.segmenter import FRAME_BYTES, Segmenter, Utterance
from sada.pipeline.arabic import normalize

LOUD = np.full(FRAME_BYTES // 2, 6000, np.int16).tobytes()
SOFT = np.full(FRAME_BYTES // 2, 400, np.int16).tobytes()
QUIET = bytes(FRAME_BYTES)


def frames(seconds: float) -> int:
    return round(seconds * 1000 / segmenter.FRAME_MS)


def cut(*parts) -> list[Utterance]:
    s = Segmenter(is_speech=lambda f: f != QUIET)
    return [u for frame, seconds in parts for _n in range(frames(seconds)) if (u := s.feed(frame))]


# ------------------------------------------------------------------ segmenter


def test_an_utterance_ends_on_a_pause():
    first, second = cut((QUIET, 1), (LOUD, 5), (QUIET, 1), (LOUD, 6), (QUIET, 1))
    assert 5 <= first.seconds <= 6 and 6 <= second.seconds <= 7
    assert len(first.pcm) == round(first.seconds * segmenter.RATE) * 2
    assert abs(second.start - 7) < 0.5  # on the clock of the live


def test_a_short_breath_does_not_cut_a_young_utterance():
    assert len(cut((LOUD, 2), (QUIET, 0.6), (LOUD, 3), (QUIET, 1))) == 1


def test_a_speaker_who_never_pauses_is_cut_at_the_quietest_moment():
    first, second = cut((LOUD, 9), (SOFT, 0.3), (LOUD, 5), (QUIET, 1))
    assert 9 <= first.seconds <= 9.6  # inside the quiet 300 ms, not at the limit
    assert abs(second.start - first.end) < 0.01  # nothing lost between the two


def test_silence_and_coughs_give_nothing():
    assert cut((QUIET, 5), (LOUD, 0.4), (QUIET, 5)) == []


def test_a_gap_forgets_what_was_being_said():
    s = Segmenter(is_speech=lambda f: f != QUIET)
    for _n in range(frames(3)):
        s.feed(LOUD)
    s.reset()
    assert [u for _n in range(frames(2)) if (u := s.feed(QUIET))] == []


def test_french_speech_never_reaches_the_arabic_model():
    class Model:
        def __init__(self, language, french=0.0):
            self.language, self.french = language, french

        def languages(self, _u):
            return {"fr": self.french, "en": 0.6}

        def recognise(self, _u):
            return Heard("…", self.language)

    loaded = []

    def french():
        loaded.append(1)
        return Model("fr")

    u = Utterance(b"", 0, 5)
    assert asr.BilingualRecogniser(Model("ar"), Model("", 0.01), french).recognise(u).language == "ar" and not loaded
    both = asr.BilingualRecogniser(Model("ar"), Model("", 0.97), french)
    assert [both.recognise(u).language for _n in range(2)] == ["fr", "fr"] and loaded == [1]


def test_a_sentence_mixing_both_languages_is_never_nonsense():
    class Said:
        def __init__(self, heard=None, french=lambda u: 0.0):
            self.heard, self.french, self.seen = heard, french, None

        def languages(self, u):
            return {"fr": self.french(u)}

        def recognise(self, u):
            self.seen = u
            return self.heard

    def hear(second, french=lambda _u: 0.2, seconds=10):
        arabic = Said(Heard("كلام", "ar"))
        ears = asr.BilingualRecogniser(arabic, Said(french=french), lambda: Said(second))
        return ears.recognise(Utterance(b"\0" * (seconds * 32000), 0, seconds)), arabic.seen

    # doubtful: the better model decides, and nothing is shown when it is lost too
    assert hear(Heard("Mes chers frères", "fr", -0.4))[0].language == "fr"
    assert hear(Heard("كلام", "ar", -0.2))[0].text == "كلام"
    assert hear(Heard("كلام", "ar", -1.1)) == (None, None)
    # Arabic that ends in French without a pause: only the Arabic is given to the Arabic model
    heard, seen = hear(None, lambda u: 0.9 if u.start > 5 else 0.01)
    assert heard.language == "ar" and (seen.start, seen.end) == (0, 6.5) and len(seen.pcm) == 6.5 * 32000


# ------------------------------------------------------------------ dropping under load


def test_speech_that_waited_too_long_is_dropped():
    now = [0.0]
    backlog = worker.Backlog(12.0, clock=lambda: now[0])
    for n in range(4):
        backlog.put(Utterance(b"", n, n + 1))
        now[0] += 5
    at, utterance = backlog.get(0)  # 20 s later, only what is under 12 s old is left
    assert (at, utterance.start, backlog.dropped) == (10.0, 2, 2)
    now[0] += 30
    assert backlog.get(0) is None and backlog.dropped == 3


# ------------------------------------------------------------------ verse safety


@pytest.fixture(scope="module")
def quran():
    return Quran([{**v, "norm": normalize(v["text"])} for v in SAMPLE_VERSES], threads=1)


def reader(quran):
    asked: list[str] = []

    def translate(text: str) -> str:
        asked.append(text)
        return f"Phrase traduite numéro {len(asked)}."

    return Meaning(quran, translate), asked


def test_a_verse_is_shown_in_its_published_translation_and_never_translated(quran):
    m, asked = reader(quran)
    verse = max(SAMPLE_VERSES, key=lambda v: len(v["text"].split()))
    (caption,) = m.read(Heard(verse["text"], "ar"), 0, 8)
    assert (caption.kind, caption.ref) == ("verse", f"{verse['surah']}:{verse['ayah']}")
    assert caption.text == meaning.shorten(verse["fr"]) and asked == []
    assert m.read(Heard(verse["text"], "ar"), 9, 17) == []  # repeated at once: not shown again


def test_a_verse_misheard_beyond_recognition_shows_nothing(quran):
    m, asked = reader(quran)
    verse = max(SAMPLE_VERSES, key=lambda v: len(v["text"].split()))
    heard = " ".join(w[:-1] + "ك" for w in verse["text"].split())
    assert m.read(Heard(heard, "ar"), 0, 8) == [] and asked == []


def test_what_follows_allah_said_is_never_translated(quran):
    m, asked = reader(quran)
    assert m.read(Heard("قال الله تعالى في كتابه إنما المؤمنون إخوة", "ar"), 0, 6) == [] and asked == []
    m.read(Heard("وهذا كلام عادي ثم يقول الله تعالى", "ar"), 20, 26)  # the quotation comes in the next utterance
    before = list(asked)
    assert m.read(Heard("كلام لم يعرفه أحد من الناس هنا", "ar"), 26.5, 30) == [] and asked == before


def test_a_vowelled_transcript_is_taken_for_a_recitation(quran):
    m, asked = reader(quran)
    assert m.read(Heard("قَالَ الرَّجُلُ لِصَاحِبِهِ فِي السُّوقِ كَلَامًا", "ar"), 0, 6) == [] and asked == []


def test_ordinary_speech_is_translated(quran):
    m, asked = reader(quran)
    (caption,) = m.read(Heard("أيها الإخوة الكرام إن حق الجار على جاره عظيم", "ar"), 0, 6)
    assert (caption.kind, caption.ref, len(asked)) == ("speech", None, 1)


def test_a_formula_inside_a_sentence_is_never_left_to_the_machine(quran):
    meaning, asked = reader(quran)
    said = "إن الحمد لله نحمده تعالى ونستعينه ونستغفره ونعوذ بالله من شرور أنفس"
    shown = [c.text for c in meaning.read(Heard("بسم الله الرحمن الرحيم " + said, "ar"), 0, 9)]
    assert not asked and any("nous Le louons, nous implorons Son aide" in text for text in shown), shown
    said = "أيها المؤمنون تذكروا قول نبيكم من غشنا فليس منا فاحذروا الغش في بيعكم وشرائكم"
    shown = [c.text for c in meaning.read(Heard(said, "ar"), 20, 29)]
    assert shown == [
        "Phrase traduite numéro 1.",
        "Celui qui nous trompe n'est pas des nôtres.",
        "Phrase traduite numéro 2.",
    ]
    assert not any("غشنا" in text for text in asked)


def test_a_sound_that_is_hardly_arabic_shows_only_what_is_known(quran):
    meaning, asked = reader(quran)
    assert meaning.read(Heard("شركة النطاع للتجارة العامة", "ar", sure=False), 0, 5) == [] and not asked
    assert [c.text for c in meaning.read(Heard("حي على الصلاة", "ar", sure=False), 9, 12)] == ["Venez à la prière."]


def test_a_known_formula_has_a_fixed_translation(quran):
    m, asked = reader(quran)
    (caption,) = m.read(Heard("إن الحمد لله نحمده ونستعينه ونستغفره", "ar"), 0, 6)
    assert caption.text.startswith("Louange à Allah") and asked == []


def test_french_speech_passes_through(quran):
    m, asked = reader(quran)
    (caption,) = m.read(Heard("Chers frères, soyons patients avec nos voisins.", "fr"), 0, 5)
    assert caption.text == "Chers frères, soyons patients avec nos voisins." and asked == []


@pytest.mark.parametrize(
    "heard",
    [
        Heard("اشتركوا في القناة", "ar"),
        Heard("أيها الإخوة الكرام إن حق الجار عظيم", "ar", logprob=-0.9),
        Heard("أيها الإخوة الكرام إن حق الجار عظيم", "ar", no_speech=0.9),
        Heard("نعم يا أخي " * 6, "ar"),
        Heard("نعم", "ar"),
    ],
)
def test_what_the_recogniser_invented_is_not_shown(quran, heard):
    m, asked = reader(quran)
    assert m.read(heard, 0, 5) == [] and asked == []


@pytest.mark.parametrize(
    ("french", "shown"),
    [
        ("craignez Dieu et la colère de Dieu", "Craignez Allah et la colère d'Allah"),
        ("il n'y a qu'un Dieu", "Il n'y a qu'un Dieu"),
        ("", None),
        ("mot mot mot mot mot mot mot mot mot", None),
        ("une phrase avec كلمة", None),
        ("bla " * 100, None),
    ],
)
def test_a_translation_is_checked_before_it_is_shown(french, shown):
    assert meaning.polish(french, "اتقوا الله") == shown


def test_a_long_text_is_cut_at_a_clause():
    text = "Une proposition assez longue pour le test, " * 20
    out = meaning.shorten(text)
    assert len(out) <= meaning.MAX_CHARS + 5 and out.endswith("test […]")


# ------------------------------------------------------------------ worker


class Ears:
    state, dropped = "local", 0

    def __init__(self, items):
        self.items, self.fed = items, 0

    def feed(self, frame):
        self.fed += 1

    def next(self, timeout):
        return self.items.pop(0) if self.items else None

    def gap(self):
        pass

    pause = gap


def test_nothing_is_heard_nor_shown_while_paused(quran):
    sent = []
    item = (0.0, Heard("أيها الإخوة الكرام إن حق الجار على جاره عظيم", "ar"), 0, 6, None)
    ears = Ears([item, item])
    w = worker.Worker(ears, reader(quran)[0], worker.Publisher("http://x", 0, post=sent.append), "none")
    w._frame(LOUD)
    w.step(0)
    assert ears.fed == 0 and all(not body["segments"] for body in sent)
    w.running.set()
    w._frame(LOUD)
    w.step(0)
    assert ears.fed == 1 and sent[-1]["segments"][0]["kind"] == "speech"
    assert set(sent[-1]) == {"run", "n", "state", "segments"}


def test_a_back_office_that_does_not_answer_is_not_an_error():
    def post(_body):
        raise OSError("down")

    assert worker.Publisher("http://x", 0, post=post).send("local", force=True) is False


# ------------------------------------------------------------------ supervisor


class Process:
    pid = None

    def __init__(self, config):
        self.config, self.returncode, self.lines, self.stdin = config, None, [], self

    def write(self, data):
        self.lines.append(data.decode().strip())

    def flush(self):
        pass

    def close(self):
        self.returncode = 0

    def poll(self):
        return self.returncode

    def wait(self, _timeout=None):
        return self.returncode


def supervise(wanted, ready=True):
    now, started = [0.0], []

    def start(config):
        started.append(Process(config))
        return started[-1]

    s = supervisor.Supervisor(
        "http://x", 0, lambda: "rtsp://cam", ask=lambda: wanted, start_process=start,
        models_ready=lambda: ready, clock=lambda: now[0],
    )  # fmt: skip

    def look(after=1.0):
        now[0] += after
        s.look()

    return s, started, look


def test_runs_only_during_a_khutba_and_when_enabled():
    wanted = {"enabled": False}
    s, started, look = supervise(wanted)
    s.follow(True, False)
    look()
    assert started == []
    wanted["enabled"] = True
    look(supervisor.ASK_S)
    assert len(started) == 1 and started[0].lines == ["run"]
    s.follow(True, True)  # microphone muted
    look()
    s.follow(True, False)
    look()
    assert started[0].lines == ["run", "pause", "run"]
    s.follow(False, False)  # prayer, intermission, end: over
    look()
    assert started[0].returncode == 0 and s.process is None
    look()
    assert len(started) == 1


def test_models_are_loaded_just_before_the_khutba_but_nothing_is_heard():
    s, started, look = supervise({"enabled": True})
    s.follow(False, False, warm=True)
    look()
    assert started[0].lines == ["pause"]


def test_models_are_fetched_ahead_of_the_first_live():
    _s, started, look = supervise({"enabled": True}, ready=False)
    look()
    assert started[0].config["fetch_only"] is True


def test_a_crash_is_retried_less_and_less_often():
    s, started, look = supervise({"enabled": True})
    s.follow(True, False)
    look()
    for wait in supervisor.BACKOFF_S:
        started[-1].returncode = 1
        look()
        n = len(started)
        look(wait - 2)
        assert len(started) == n, wait
        look(2)
        assert len(started) == n + 1, wait


def test_a_silent_back_office_changes_nothing():
    wanted = {"enabled": True}
    s, started, look = supervise(wanted)
    s.follow(True, False)
    look()

    def silent():
        raise OSError

    s._ask = silent
    look(supervisor.ASK_S)
    assert s.process is started[0] and started[0].returncode is None


def test_only_a_khutba_is_followed(monkeypatch):
    from types import SimpleNamespace

    from sada.orchestrator import Orchestrator
    from sada.state import State

    seen = []
    o = Orchestrator.__new__(Orchestrator)
    o.captions = SimpleNamespace(
        follow=lambda active, muted, warm, position: seen.append((active, muted, warm, position))
    )
    o.encoder = SimpleNamespace(position=lambda: (1, 42.0), current_recording=lambda: "live_2.mkv")
    for state in State:
        o._follow_captions(SimpleNamespace(state=state, stream_on=state != State.IDLE, mic_muted=False))
        khutba = state == State.KHUTBA
        assert seen[-1] == (khutba, False, state == State.BEFORE, (1, 42.0) if khutba else None), state


def test_nothing_of_the_live_waits_for_the_captions():
    s, _started, _look = supervise({"enabled": True})
    s._ask = s._start = None  # `follow` must not touch them
    s.follow(True, False)


# ------------------------------------------------------------------ models and settings


def test_the_models_folder_can_be_moved(monkeypatch, tmp_path):
    monkeypatch.setenv("SADA_CAPTIONS_MODELS", str(tmp_path))
    s = settings.load()
    assert models.asr_folder(s).parent == tmp_path and models.mt_path(s).name == settings.MT_FILE
    assert not models.asr_ready(s)
    monkeypatch.setenv("SADA_CAPTIONS_ASR_MODEL", "someone/else")
    assert settings.load().asr_revision == ""  # the default revision belongs to the default model


def test_the_recognition_model_gets_its_metadata_without_touching_the_original(tmp_path):
    (tmp_path / "model.int8.onnx").write_bytes(b"weights")
    out = models.nemo_ctc(tmp_path).read_bytes()
    assert out.startswith(b"weights") and b"vocab_size" in out and b"EncDecHybridRNNTCTCBPEModel" in out
    assert (tmp_path / "model.int8.onnx").read_bytes() == b"weights"


def test_settled_words_are_given_to_the_translation_model():
    from sada.captions.translate import prompt

    assert "translates to" not in prompt("استثمرنا في كل شيء") and prompt("استثمرنا في كل شيء").endswith(
        "استثمرنا في كل شيء"
    )
    assert "صلة الرحم translates to le maintien des liens de parenté" in prompt("أوصيكم بصِلة الرحم وصلة الرحم")
