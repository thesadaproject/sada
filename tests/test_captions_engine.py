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


#: Verses a formula or a hadith of the khutba shares its words with.
NEAR_FORMULAS = [
    {
        "surah": 18,
        "ayah": 17,
        "text": "۞ وترى الشمس إذا طلعت تزاور عن كهفهم ذات اليمين وإذا غربت تقرضهم ذات الشمال وهم في فجوة منه  ذلك من آيات الله  من يهد الله فهو المهتد ۖ ومن يضلل فلن تجد له وليا مرشدا",
        "fr": "Tu aurais vu le soleil, quand il se lève, s'écarter de leur caverne vers la droite, et quand il se couche, passer à leur gauche, tandis qu'eux-mêmes sont là dans une partie spacieuse (de la caverne)... Cela est une des merveilles d'Allah. Celui qu'Allah guide, c'est lui le bien-guidé. Et quiconque Il égare, tu ne trouveras alors pour lui aucun allié pour le mettre sur la bonne voie.",  # noqa: E501
    },
    {
        "surah": 37,
        "ayah": 35,
        "text": "إنهم كانوا إذا قيل لهم لا إله إلا الله يستكبرون",
        "fr": "Quand on leur disait: «Point de divinité à part Allah», ils se gonflaient d'orgueil,",
    },
    {
        "surah": 1,
        "ayah": 1,
        "text": "بسم الله الرحمن الرحيم",
        "fr": "Au nom d'Allah, le Tout Miséricordieux, le Très Miséricordieux.",
    },
    {
        "surah": 16,
        "ayah": 98,
        "text": "فإذا قرأت القرآن فاستعذ بالله من الشيطان الرجيم",
        "fr": "Lorsque tu lis le Coran, demande la protection d'Allah contre le Diable banni.",
    },
    {
        "surah": 28,
        "ayah": 16,
        "text": "قال رب إني ظلمت نفسي فاغفر لي فغفر له إنه هو الغفور الرحيم",
        "fr": "Il dit: «Seigneur, je me suis fait du tort à moi-même; pardonne-moi». Et Il lui pardonna. C'est Lui "
        "vraiment le Pardonneur, le Miséricordieux!",
    },
    {
        "surah": 65,
        "ayah": 2,
        "text": "وأقيموا الشهادة لله ذلكم يوعظ به من كان يؤمن بالله واليوم الآخر ومن يتق الله يجعل له مخرجا",
        "fr": "Voilà ce à quoi est exhorté celui qui croit en Allah et au Jour dernier.",
    },
]


@pytest.fixture(scope="module")
def quran():
    known = [v for v in SAMPLE_VERSES if (v["surah"], v["ayah"]) != (1, 1)]
    return Quran([{**v, "norm": normalize(v["text"])} for v in [*NEAR_FORMULAS, *known]], threads=1)


@pytest.fixture(autouse=True)
def _made_up_answers(monkeypatch):
    """The translator of these tests answers anything: what is thought of an answer is in test_captions_translation."""
    monkeypatch.setattr(meaning, "doubtful", lambda _arabic, _french: "")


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
    said = "إن الحمد لله نحمده تعالى ونستعينه ونستغفره ونعوذ بالله من شرور أنفسنا"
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


INTENTIONS = "إنما الأعمال بالنيات وإنما لكل امرئ ما نوى"


@pytest.mark.parametrize(
    ("said", "never"),
    [
        ("من كان يؤمن بالله واليوم الآخر فليكرم ضيفه", "se taise"),
        ("من كان يؤمن بالله واليوم الآخر فلا يؤذ جاره", "se taise"),
        ("من كان يؤمن بالله واليوم الآخر فليصل رحمه", "se taise"),
        ("من كان يؤمن بالله واليوم الآخر فليحسن إلى والديه", "se taise"),
        ("وأشهد أن موسى عبده ورسوله", "Muhammad"),
        ("لا يؤمن أحدكم حتى يحب لأخيه ما يكره لنفسه", "aime"),
        ("المسلم أخو المسلم لا يخذله", "opprime"),
        ("ليست كل بدعة ضلالة", "égarement"),
        ("ليست كل بدعة ضلالة وكل ضلالة في النار", "égarement"),
        ("وكل بدعة ضلالة وليس كل ضلالة في النار", "Feu"),
        ("ليس إنما الأعمال بالنيات", "intention"),
        ("كل بدعة ليست ضلالة", "égarement"),
        ("وأشهد أن عيسى عبده ورسوله", "Muhammad"),
        ("ليس صحيحا أن من غشنا فليس منا", "trompe"),
        ("من غشنا فهو منا", "trompe"),
        ("وخلق الناس بخلق حسن", "comporte"),
        ("إنما الأعمال بالنيات وإنما لكل امرئ ما نوى إلا القليل", "intention"),
        ("فغفر له إنه هو الغفور الرحيم", "Demandez"),
        ("من قال لا إله إلا الله دخل الجنة", "Il n'y a de divinité"),
    ],
)
def test_a_fixed_text_is_never_shown_for_another_sentence(quran, said, never):
    m, _asked = reader(quran)
    shown = [c.text for c in m.read(Heard(said, "ar"), 0, 6)]
    assert not any(never in text for text in shown), shown


@pytest.mark.parametrize("said", ["ولا إله إلا الله", "يقول لا إله إلا الله", "لهم لا إله إلا الله محمد"])
def test_ritual_words_do_not_name_the_verse_that_quotes_them(quran, said):
    m, _asked = reader(quran)
    assert all(c.kind == "speech" for c in m.read(Heard(said, "ar"), 0, 5))


def test_the_end_of_a_verse_said_for_itself_does_not_name_it(quran):
    """The opening of a khutba ends like 18:17, whose beginning tells of the sun and a cave."""
    m, asked = reader(quran)
    assert m.read(Heard("ويجعل له مخرجا فغفر له إنه هو الغفور الرحيم", "ar"), 0, 6) == [] and asked == []
    guided = "من يهده الله جل وعلا فهو المهتد ومن يضلل فلن تجد له وليا مرشدا"
    (caption,) = m.read(Heard(guided, "ar"), 20, 28)  # a formula of respect inside it changes nothing
    assert (caption.kind, caption.ref) == ("verse", "18:17") and caption.text.startswith("Celui qu'Allah guide, c'est")
    assert m.read(Heard(guided.replace("مرشدا", "كريما"), "ar"), 90, 98) == [] and asked == []


def test_the_end_of_a_verse_follows_its_beginning(quran):
    m, _asked = reader(quran)
    assert m.read(Heard("قال رب إني ظلمت", "ar"), 0, 4) == []
    (caption,) = m.read(Heard("نفسي فاغفر لي فغفر له إنه هو الغفور الرحيم", "ar"), 4.5, 9)
    assert caption.ref == "28:16"


def test_speech_that_resembles_the_quran_does_not_announce_a_verse(quran):
    """« whom He leads astray… » is said in the opening: what follows it is no recitation going on."""
    m, _asked = reader(quran)
    assert m.read(Heard("ومن يضلل فلن تجد له وليا مرشدا", "ar"), 0, 4) == []
    assert not any(c.kind == "verse" for c in m.read(Heard("سبحانه فغفر له إنه هو الغفور الرحيم", "ar"), 4.5, 9))


def test_an_old_announcement_does_not_name_a_later_piece(quran):
    m, _asked = reader(quran)
    said = "قال الله تعالى كلاما عظيما أيها الإخوة الكرام فاسمعوا وتدبروا فغفر له إنه هو الغفور الرحيم"
    assert not any(c.kind == "verse" for c in m.read(Heard(said, "ar"), 0, 9))


def test_the_words_of_a_formula_do_not_name_a_verse():
    """The basmala said after the seeking of protection is close to 27:30, which quotes it."""
    quoted = {
        "surah": 27,
        "ayah": 30,
        "text": "إنه من سليمان وإنه بسم الله الرحمن الرحيم",
        "fr": "Elle vient de Salomon",
    }
    m = Meaning(Quran([{**v, "norm": normalize(v["text"])} for v in [quoted, *NEAR_FORMULAS]], threads=1))
    m.read(Heard("السميع العليم من الشيطان الرجيم", "ar"), 0, 4)
    assert [c.ref for c in m.read(Heard("بسم الله الرحمن الرحيم", "ar"), 4.5, 7)] == ["1:1"]
    assert [c.ref for c in m.read(Heard(quoted["text"], "ar"), 20, 25)] == ["27:30"]


def test_a_lone_and_belongs_to_the_next_word(quran):
    m, asked = reader(quran)
    (caption,) = m.read(Heard("إن الحمد لله نحمده و نستعينه و نستغفره", "ar"), 0, 6)
    assert caption.text.startswith("Louange à Allah : nous Le louons") and asked == []


def test_a_garbled_hadith_is_not_translated(quran):
    m, asked = reader(quran)
    m.read(Heard("ألا وإن في الجسد مدغة إذا حت صلح الجسد كله وإذا فسدت هات المدغة إذا فسدت", "ar"), 0, 9)
    assert asked == []
    m.read(Heard("أما بعد فيا عباد الله أوصيكم ونفسي بتقوى الله فهي العصمة من الفتن والنجاة", "ar"), 20, 29)
    assert asked == ["أما بعد فيا عباد الله", "فهي العصمة من الفتن والنجاة"]


def test_only_sure_texts_unless_the_mosque_asks_for_more(quran):
    asked = []
    m = Meaning(quran, lambda text: asked.append(text) or "Traduction de la machine", machine=False)
    speech = "أيها الإخوة الكرام إن حق الجار على جاره عظيم"
    assert m.read(Heard(speech, "ar"), 0, 6) == [] and m.read(Heard(speech, "ar"), 9, 15, "Du fournisseur") == []
    assert [c.kind for c in m.read(Heard("الحمد لله رب العالمين", "ar"), 20, 24)] == ["verse"]
    assert len(m.read(Heard("من غشنا فليس منا", "ar"), 30, 34)) == 1
    assert len(m.read(Heard("Chers frères, soyons patients avec nos voisins.", "fr"), 40, 45)) == 1
    assert asked == []


def test_a_hadith_that_opens_like_a_verse_is_not_that_verse(quran):
    m, asked = reader(quran)
    assert m.read(Heard("من كان يؤمن بالله واليوم الآخر فليحسن إلى والديه", "ar"), 0, 6) == [] and asked == []
    (caption,) = m.read(Heard("من كان يؤمن بالله واليوم الآخر فليكرم ضيفه", "ar"), 9, 15)
    assert caption.kind == "speech" and "honore son hôte" in caption.text


@pytest.mark.parametrize(
    ("said", "ref"),
    [
        ("الحمد لله رب العالمين", "1:2"),
        ("الحمد لله رب العالمين والصلاة والسلام على أشرف المرسلين", "1:2"),
        ("بسم الله الرحمن الرحيم إن الحمد لله نحمده ونستعينه ونستغفره", "1:1"),
        ("قال الله تعالى فغفر له إنه هو الغفور الرحيم", "28:16"),
        ("قال رب إني ظلمت نفسي فاغفر لي فغفر له إنه هو الغفور الرحيم", "28:16"),
    ],
)
def test_what_the_quran_says_is_shown_in_its_published_translation(quran, said, ref):
    m, _asked = reader(quran)
    first = m.read(Heard(said, "ar"), 0, 6)[0]
    assert (first.kind, first.ref) == ("verse", ref)
    if "نحمده" in said:
        assert "nous Le louons" in reader(quran)[0].read(Heard("هذا كلام " + said, "ar"), 99, 105)[-1].text
    assert first.text == next(v["fr"] for v in quran.verses if f"{v['surah']}:{v['ayah']}" == ref)


@pytest.mark.parametrize(
    ("said", "french"),
    [
        (INTENTIONS, "Les actes ne valent que par les intentions"),
        ("إنما الأعمال بالنيات", "Les actes ne valent que par les intentions."),
        ("اتق الله حيثما كنت", "Crains Allah où que tu sois."),
        ("المؤمن للمؤمن كالبنيان", "Le croyant est pour le croyant comme un édifice."),
        ("وكل بدعة ضلالة", "Toute innovation est un égarement."),
        ("إنما الأعمال بالنياط", None),  # another ending
        (INTENTIONS.replace("الأعمال", "الأعمال الأعمال"), "Les actes ne valent"),  # a word repeated
        ("فإن أسدق الحديث كتاب الله وخير الهدي هدي محمد صلى الله عليه وسلم", "La parole la plus véridique"),
        ("فاستغفروه إنه هو الغفور الرحيم", "Demandez-Lui pardon"),
        ("أعوذ بالله من الشيطان الرجيم", "Je cherche protection"),
        ("ولا إله إلا الله", "Il n'y a de divinité qu'Allah."),
        ("الله أكبر الله أكبر الله أكبر الله أكبر", "Allah est le Plus Grand."),
    ],
)
def test_a_formula_is_recognised_word_by_word(quran, said, french):
    m, asked = reader(quran)
    shown = m.read(Heard(said, "ar"), 0, 6)
    assert len(shown) == 1 and (shown[0].text.startswith(french) and not asked if french else asked)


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


def test_a_long_verse_shows_the_clauses_recited():
    text = " ".join(f"Proposition numéro {n} de ce long verset," for n in range(30))
    first, middle, last = (meaning.excerpt(text, part) for part in ((0, 0.2), (0.5, 0.6), (0.9, 1)))
    assert first.startswith("Proposition numéro 0 ") and first.endswith(" […]")
    assert middle.startswith("[…] Proposition") and "numéro 15 " in middle and middle.endswith(" […]")
    assert last.startswith("[…] Proposition") and last.endswith("numéro 29 de ce long verset,")
    assert max(map(len, (first, middle, last))) <= meaning.MAX_CHARS + 10
    assert meaning.excerpt("Un verset court.", (0.5, 1)) == "Un verset court."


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


def test_the_console_is_told_when_nothing_is_translated(quran):
    sent = []
    w = worker.Worker(
        Ears([]), reader(quran)[0], worker.Publisher("http://x", 0, post=sent.append), "none",
        translates=lambda state: state == "remote",
    )  # fmt: skip
    w.step(0)
    w.ears.state = "starting"
    w.publisher.send(w.ears.state, force=True)
    w.publisher._said = 0.0
    w.ears.state = "remote"
    w.publisher._said = float("-inf")
    w.step(0)
    assert [body["state"] for body in sent] == ["untranslated", "starting", "remote"]


def test_nothing_more_is_written_once_the_captions_are_turned_off(quran, tmp_path):
    import httpx

    from sada.captions.draft import Draft

    status = [200]

    def post(_body):
        httpx.Response(status[0], request=httpx.Request("POST", "http://x")).raise_for_status()

    item = (0.0, Heard("أيها الإخوة الكرام إن حق الجار على جاره عظيم", "ar"), 40, 46, None)
    book = Draft(str(tmp_path / "captions.jsonl"), clock=lambda: 1000.0, monotonic=lambda: 50.0)
    book.place(0, 900.0)
    w = worker.Worker(Ears([item] * 3), reader(quran)[0], worker.Publisher("http://x", 0, post=post), "none", book)
    w.running.set()
    for status[0], lines in ((200, 1), (409, 1), (200, 2)):
        w.step(0)
        assert len(book.path.read_text(encoding="utf-8").splitlines()) == lines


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


def supervise(wanted, ready=True, ready_when=None):
    now, started = [0.0], []

    def start(config):
        started.append(Process(config))
        return started[-1]

    s = supervisor.Supervisor(
        "http://x", 0, lambda: "rtsp://cam", ask=lambda: wanted, start_process=start,
        models_ready=ready_when or (lambda: ready), clock=lambda: now[0],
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


def test_nothing_is_downloaded_during_a_live():
    s, started, look = supervise({"enabled": True}, ready=False)
    look()
    assert started[0].config["fetch_only"] is True
    s.follow(False, False, live=True)  # a class, a prayer: the network belongs to the live
    look()
    assert started[0].returncode == 0 and s.process is None
    s.follow(True, False, live=True)
    look()
    assert len(started) == 2 and started[1].config["fetch_only"] is False
    s.follow(False, False)
    look()
    look()
    assert started[-1].config["fetch_only"] is True and len(started) == 3


def test_a_download_that_leaves_a_file_missing_is_a_failure():
    here = []
    s, started, look = supervise({"enabled": True}, ready_when=lambda: bool(here))
    look()
    for wait in (*supervisor.FETCH_BACKOFF_S, supervisor.FETCH_BACKOFF_S[-1]):
        started[-1].returncode = 0  # says it worked
        n = len(started)
        look()
        look(wait - 2)
        assert len(started) == n, wait
        look(2)
        assert len(started) == n + 1 and started[-1].config["fetch_only"], wait
    started[-1].returncode = 1
    look()
    n = len(started)
    s.follow(True, False)  # a failed download does not delay a khutba
    look()
    assert len(started) == n + 1 and started[-1].config["fetch_only"] is False
    s.follow(False, False)
    here.append(1)
    look()
    look(9000)
    assert len(started) == n + 1


def test_the_translation_model_is_only_fetched_when_it_is_used():
    wanted = {"enabled": True}
    s, started, look = supervise(wanted, ready=False)
    look()
    assert started[0].config["fetch_only"] is True and started[0].config["machine"] is False
    wanted["machine"] = True
    look(supervisor.ASK_S)
    assert started[0].returncode == 0 and started[1].config["machine"] is True


def test_the_translation_server_never_outlives_its_starter():
    import os
    import signal
    import subprocess
    import sys
    import time

    from sada.captions import leash

    server = "import os, time; print(os.getpid(), flush=True); time.sleep(60)"
    starter = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, {leash.__file__!r}, sys.executable, '-c', {server!r}], stdin=subprocess.PIPE)\n"
        "time.sleep(60)"
    )
    process = subprocess.Popen([sys.executable, "-c", starter], stdout=subprocess.PIPE)
    pid = int(process.stdout.readline())
    process.kill()  # not asked to stop: no time to close anything
    process.wait()
    for _n in range(100):
        try:
            os.kill(pid, 0) if os.name != "nt" else None
        except OSError:
            return
        if os.name == "nt":
            return
        time.sleep(0.05)
    os.kill(pid, signal.SIGKILL)
    raise AssertionError("the server is still there")


def test_a_download_is_checked_and_goes_on_where_it_stopped(monkeypatch, tmp_path):
    import huggingface_hub

    monkeypatch.setenv("SADA_CAPTIONS_MODELS", str(tmp_path))
    monkeypatch.setenv("SADA_CAPTIONS_MT_FILE", "another.gguf")
    folders = []

    def download(_name, revision, local_dir, allow_patterns):
        folders.append(local_dir)
        local_dir.mkdir(parents=True, exist_ok=True)
        if len(folders) == 1:
            raise OSError("cut")
        for name in ("model.int8.onnx", "vocab.txt", "model.bin"):
            (local_dir / name).write_bytes(b"x")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", download)
    with pytest.raises(OSError):
        models.fetch(settings.load())
    with pytest.raises(models.ModelError):  # the translation file has another name in that repository
        models.fetch(settings.load())
    assert folders[0] == folders[1] and models.asr_ready(settings.load())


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
        follow=lambda active, muted, warm, position, live: seen.append((active, muted, warm, position))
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
