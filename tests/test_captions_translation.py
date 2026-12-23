"""The machine translation of the captions: what the model is asked, and what is hidden of its answers."""

from __future__ import annotations

import re

import pytest

from sada.captions import formulas, meaning, translate
from sada.captions.doubt import doubtful
from sada.captions.sayings import SAYINGS
from sada.pipeline.arabic import normalize


@pytest.mark.parametrize(
    ("arabic", "french", "why"),
    [
        # all of them written by the model on real sermons
        ("هل كنت فعلا في ما مضى من سنتك مقبلا غير مدبر على ربك بصدق ارجع",
         "As-tu vraiment, au cours de ta vie passée, été un serviteur fidèle de ton Seigneur ? Retourne.",
         "negation lost"),
        ("إرجع إلى الله بالتوبة النصوح و بالدعاء يا ربي", "Par la prière, adresse-toi à Allah : « Ô mon fils »", "attribution"),
        ("بسغدي تسقه تسقير القران بماء الوحي من خلال تلاوة القران بالتدبر",
         "Que Dieu te bénisse, que tu puisses boire l'eau de la révélation par la récitation du Coran", "attribution"),
        ("وأشهد أن محمدا عبده ورسوله وصفيه من خلقه وحبيبه",
         "Muhammad, son serviteur, son messager, sa parure, son créateur, son ami", "attribution"),
        ("تأتي التحلية ثم السقي خسك القلب بد تسقيه", "La purification vient, puis l'arrosage du cœur", "dialect"),
        # and the other ways to go wrong
        ("هذا حال كثير من الناس في زماننا", "Le Prophète a dit que c'est l'état des gens de notre temps", "attribution"),
        ("قارون استعمل ماله في الظلم والفساد", "Napoléon et son ami Bertrand ont utilisé l'argent", "name"),
        ("الصلاة على الرسول أيها المؤمنون أمر عظيم", "La prière envers le Messager, ô croyants, est importante", "attribution"),
        ("قال سيدنا رسول الله الحديث صحيح", "Le Messager d'Allah ﷺ a dit : « Le hadith est authentique. »", "attribution"),
        ("ومن عذاب النار آمين آمين", "Qui, et ceux qui subissent le châtiment du feu", "invocation"),
        ("والمحافظة على الفرائض والإكثار من النوافل وصحبة الأخيار", "Les obligations", "length"),
        ("الإنسان يحب المال والجاه في الدنيا", "L'homme n'aime pas l'argent ni le prestige ici-bas", "negation added"),
    ],
)  # fmt: skip
def test_a_doubtful_translation_is_named_and_hidden(arabic, french, why):
    assert doubtful(arabic, french) == why
    assert meaning.polish(french, arabic) is None


@pytest.mark.parametrize(
    ("arabic", "french"),
    [
        ("الإسلام لا يحرم التمتع بالطيبات في الدنيا", "L'islam n'interdit pas de profiter des bonnes choses ici-bas"),
        ("استثمرنا في كل شيء إلا في قلوبنا", "Nous avons investi dans tout, sauf dans nos cœurs"),
        ("نسينا أن العمر قصير وأن الوقت يمضي", "Nous avons oublié que la vie est courte et que le temps passe"),
        ("قارون استعمل ماله في الظلم والفساد", "Aujourd'hui, Qaroun a utilisé ses richesses pour l'injustice"),
        ("روى الإمام البخاري ومسلم", "Rapporté par l'imam Al-Boukhari et Mouslim"),
        ("قال سيدنا رسول الله في الحديث الشريف", "Notre maître, le Messager d'Allah, a dit dans le noble hadith"),
        ("فكيف يمكن للثروة أن تطغي صاحبها", "Comment la richesse peut-elle dominer son propriétaire ?"),
        (
            "مقاومة إغراء الدنيا وعدم الانجراف يحتاج إلى صبر",
            "Résister à la tentation et ne pas se laisser emporter demande",
        ),
        ("ولا يزال الرجل يتحرى الخير لابد من ذلك", "L'homme continue de rechercher le bien, il le faut"),
        ("كتاب الله جل وعلا بين يديك", "Le Livre d'Allah, Puissant et Majestueux, est devant toi"),
        ("ضع يدك على رأسك وانظر ما عندك من عمل", "Mets la main sur ta tête et regarde quelles œuvres tu possèdes"),
        (
            "الله سبحانه وتعالى إخوتي ونحن في سيرنا إلى الله في سيرنا إلى الله",
            "Allah, mes frères, et nous, dans notre chemin vers Allah",
        ),
        ("يا رب اجعلني من التوابين", "Seigneur, fais de moi l'un de ceux qui se repentent"),
    ],
)
def test_an_ordinary_translation_is_let_through(arabic, french):
    assert doubtful(arabic, french) == ""


def test_the_settled_words_are_found_with_a_prefix_and_any_spelling():
    assert "le Messager d'Allah" in translate.prompt("ورسول الله بين لنا ذلك")
    assert "cette vertu" in translate.prompt("لأنه عبر هذا الخلق")
    assert "translates to" not in translate.prompt("خلقنا الناس جميعا")
    both = translate.prompt("ارجع بالتوبة النصوح")
    assert "le repentir sincère" in both and "le repentir\n" not in both


def test_the_spellings_of_the_maghreb_are_written_as_the_model_knows_them():
    assert translate.clean("في هاته السنة") == "في هذه السنة"
    assert translate.clean("هاتهم") == "هاتهم"


def test_french_is_elided():
    assert translate.tidy("la injustice, ma expérience et le homme") == "l'injustice, mon expérience et le homme"
    assert translate.tidy("le onze, la une, que il parle") == "le onze, la une, qu'il parle"


@pytest.fixture
def model(monkeypatch):
    """A translator without its server; `answers` are what the model says, `asked` the messages it got."""
    t = translate.LocalTranslator.__new__(translate.LocalTranslator)
    t.key, t.url, t.asked, t.answers, t.now = "", "", [], [], 0.0
    t.process = type("P", (), {"poll": lambda self: None})()
    t.clock = lambda: t.now
    t._before = ("", "", -1e9)

    def post(_url, body, **_k):
        t.asked.append(body["messages"])
        return {"choices": [{"message": {"content": t.answers.pop(0)}}]}

    monkeypatch.setattr(translate.httpclient, "post_json", post)
    return t


def test_the_sentence_before_is_given_as_an_earlier_turn(model):
    model.answers = ["Nous avons investi dans tout", "sauf dans nos cœurs", "Autre sujet"]
    model("استثمرنا في كل شيء")
    model.now = 8
    model("إلا في قلوبنا")
    assert [m["role"] for m in model.asked[0]] == ["user"]
    assert [m["role"] for m in model.asked[1]] == ["user", "assistant", "user"]
    assert model.asked[1][1]["content"] == "Nous avons investi dans tout"
    model.now = 8 + translate.CONTEXT_S + 1  # a recitation or a silence went by
    model("وهذا موضوع آخر")
    assert len(model.asked[2]) == 1


def test_a_doubtful_sentence_never_leads_the_next_one_astray(model):
    model.answers = ["Le Prophète a dit cela aux gens", "La suite"]
    model("هذا حال الناس")
    model("وهذه هي البقية")
    assert len(model.asked[1]) == 1


def test_the_sayings_are_complete_and_never_mistaken_for_one_another():
    seen = set()
    for arabic, french, source in SAYINGS:
        assert normalize(arabic) not in seen, arabic
        seen.add(normalize(arabic))
        assert len(arabic.split()) >= 3 and french.strip() and not re.search("[\u0600-\u06ff]", french)
        assert re.fullmatch(
            r"usage|(?:after )?(?:Bukhari|Muslim|Tirmidhi|Ibn Majah|Abu Dawud) \d+.*|Coran \d+:\d+", source
        )
    known = {normalize(k) for k in formulas.SENTENCES}
    truth, lie = (
        normalize("إن الصدق يهدي إلى البر وإن البر يهدي إلى الجنة"),
        "وإن الكذب يهدي إلى الفجور وإن الفجور يهدي إلى النار",
    )
    if truth in known:  # connected: the matcher must tell the two halves of the hadith apart
        for said, french in ((truth, "Paradis"), (normalize(lie), "Feu")):
            shown = " ".join(f for _s, _e, f in formulas.find(said.split()))
            assert french in shown and ("Feu" in shown) != ("Paradis" in shown)
