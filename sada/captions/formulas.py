"""Sentences said in nearly every khutba, translated by hand: the opening, the call to prayer, well-known hadiths, the
closing invocations. They are said fast or chanted, so they are translated badly, and they are the ones everybody in
the room knows.

A fixed text is shown only when every word of it was heard: a hadith whose last word differs is another hadith. What the
Quran says is not here, its verses are looked up first (see `meaning`).
"""

from __future__ import annotations

from ..pipeline.arabic import normalize
from .sayings import SAYINGS

#: Arabic as it is said -> French as it is shown ("" : said with the rest, nothing of its own to show).
SENTENCES = {
    # khutbat al-haja, the opening
    "إن الحمد لله نحمده ونستعينه ونستغفره": "Louange à Allah : nous Le louons, nous implorons Son aide et Son pardon.",
    "إن الحمد لله نحمده تعالى ونستعينه ونستغفره": (
        "Louange à Allah : nous Le louons, nous implorons Son aide et Son pardon."
    ),
    "ونعوذ بالله من شرور أنفسنا": "Nous cherchons protection auprès d'Allah contre le mal de nos âmes",
    "ونعوذ بالله من شرور أنفسنا ومن سيئات أعمالنا": (
        "Nous cherchons protection auprès d'Allah contre le mal de nos âmes et contre nos mauvaises actions."
    ),
    "ونعوذ بالله من شرور أنفسنا وسيئات أعمالنا": (
        "Nous cherchons protection auprès d'Allah contre le mal de nos âmes et contre nos mauvaises actions."
    ),
    "من يهده الله فلا مضل له ومن يضلل فلا هادي له": (
        "Celui qu'Allah guide, nul ne peut l'égarer ; celui qu'Il égare, nul ne peut le guider."
    ),
    "أشهد أن لا إله إلا الله وحده لا شريك له": "J'atteste qu'il n'y a de divinité qu'Allah, Seul, sans associé.",
    "أشهد أن لا إله إلا الله وحده لا شريك له له الملك وله الحمد وهو على كل شيء قدير": (
        "J'atteste qu'il n'y a de divinité qu'Allah, Seul, sans associé. À Lui la royauté, à Lui la louange, et Il est "
        "capable de toute chose."
    ),
    "وأشهد أن محمدا عبده ورسوله": "J'atteste que Muhammad est Son serviteur et Son messager.",
    "أشهد أن محمدا رسول الله": "J'atteste que Muhammad est le messager d'Allah.",
    "فإن أصدق الحديث كتاب الله وخير الهدي هدي محمد صلى الله عليه وسلم": (
        "La parole la plus véridique est le Livre d'Allah, et la meilleure guidée est celle de Muhammad ﷺ."
    ),
    "وشر الأمور محدثاتها وكل محدثة بدعة": (
        "Les pires choses sont celles nouvellement introduites dans la religion, et toute chose nouvellement introduite "
        "dans la religion est une innovation."
    ),
    "وكل بدعة ضلالة وكل ضلالة في النار": (
        "Toute innovation est un égarement, et tout égarement mène au Feu."
    ),
    "أوصي نفسي وإياكم بتقوى الله": "Je vous recommande, ainsi qu'à moi-même, la crainte pieuse d'Allah.",
    "أوصيكم ونفسي بتقوى الله": "Je vous recommande, ainsi qu'à moi-même, la crainte pieuse d'Allah.",
    # the same, said in halves
    "من يهده الله فلا مضل له": "Celui qu'Allah guide, nul ne peut l'égarer.",
    "ومن يضلل فلا هادي له": "Celui qu'Allah égare, nul ne peut le guider.",
    "فإن أصدق الحديث كتاب الله": "La parole la plus véridique est le Livre d'Allah.",
    "وخير الهدي هدي محمد": "La meilleure guidée est celle de Muhammad ﷺ.",
    "وخير الهدي هدي محمد صلى الله عليه وسلم": "La meilleure guidée est celle de Muhammad ﷺ.",
    "وشر الأمور محدثاتها": "Les pires choses sont celles nouvellement introduites dans la religion.",
    "وكل محدثة بدعة": "Toute chose nouvellement introduite dans la religion est une innovation.",
    "وكل بدعة ضلالة": "Toute innovation est un égarement.",
    "وكل ضلالة في النار": "Tout égarement mène au Feu.",
    # the call to prayer, just before the khutba and after it
    "الله أكبر": "Allah est le Plus Grand.",
    "حي على الصلاة": "Venez à la prière.",
    "حي على الفلاح": "Venez à la réussite.",
    "قد قامت الصلاة": "La prière va commencer.",
    "لا إله إلا الله": "Il n'y a de divinité qu'Allah.",
    "أشهد أن لا إله إلا الله": "J'atteste qu'il n'y a de divinité qu'Allah.",
    "أعوذ بالله من الشيطان الرجيم": "Je cherche protection auprès d'Allah contre Satan le banni.",
    "لا إله إلا الله وحده لا شريك له له الملك وله الحمد وهو على كل شيء قدير": (
        "Il n'y a de divinité qu'Allah, Seul, sans associé. À Lui la royauté, à Lui la louange, et Il est capable de "
        "toute chose."
    ),
    # hadiths
    "إنما الأعمال بالنيات وإنما لكل امرئ ما نوى": (
        "Les actes ne valent que par les intentions, et chacun n'a que ce dont il a eu l'intention."
    ),
    "إنما الأعمال بالنيات": "Les actes ne valent que par les intentions.",
    "وإنما لكل امرئ ما نوى": "Chacun n'a que ce dont il a eu l'intention.",
    "من غشنا فليس منا": "Celui qui nous trompe n'est pas des nôtres.",
    "لا يؤمن أحدكم حتى يحب لأخيه ما يحب لنفسه": (
        "Aucun de vous n'est vraiment croyant tant qu'il n'aime pas pour son frère ce qu'il aime pour lui-même."
    ),
    "ألا وإن في الجسد مضغة إذا صلحت صلح الجسد كله": (
        "Il y a dans le corps un morceau de chair : s'il est sain, tout le corps est sain ;"
    ),
    "ألا وإن في الجسد مضغة إذا صلحت صلح الجسد كله وإذا فسدت فسد الجسد كله ألا وهي القلب": (
        "Il y a dans le corps un morceau de chair : s'il est sain, tout le corps est sain, et s'il est corrompu, tout "
        "le corps est corrompu : c'est le cœur."
    ),
    "ألا وإن في الجسد مضغة": "Il y a dans le corps un morceau de chair :",
    "إذا صلحت صلح الجسد كله": "S'il est sain, tout le corps est sain ;",
    "فسد الجسد كله ألا وهي القلب": "tout le corps est corrompu : c'est le cœur.",
    "ألا وهي القلب": "c'est le cœur.",
    "وإذا فسدت فسد الجسد كله": "et s'il est corrompu, tout le corps est corrompu.",
    "المسلم من سلم المسلمون من لسانه ويده": (
        "Le musulman est celui dont la langue et la main épargnent les musulmans."
    ),
    "المسلم أخو المسلم لا يظلمه": "Le musulman est le frère du musulman : il ne l'opprime pas.",
    "المسلم أخو المسلم": "Le musulman est le frère du musulman.",
    "المؤمن للمؤمن كالبنيان": "Le croyant est pour le croyant comme un édifice.",
    "المؤمن للمؤمن كالبنيان يشد بعضه بعضا": (
        "Le croyant est pour le croyant comme un édifice dont les parties se soutiennent l'une l'autre."
    ),
    "كلكم راع وكلكم مسؤول عن رعيته": "Chacun de vous est un berger, et chacun est responsable de son troupeau.",
    "كلكم راع وكلكم مسؤول": "Chacun de vous est un berger, et chacun est responsable.",
    "من كان يؤمن بالله واليوم الآخر فليقل خيرا أو ليصمت": (
        "Que celui qui croit en Allah et au Jour dernier dise du bien ou se taise."
    ),
    "من كان يؤمن بالله واليوم الآخر فليكرم ضيفه": "Que celui qui croit en Allah et au Jour dernier honore son hôte.",
    "من كان يؤمن بالله واليوم الآخر فلا يؤذ جاره": (
        "Que celui qui croit en Allah et au Jour dernier ne fasse pas de tort à son voisin."
    ),
    "من كان يؤمن بالله واليوم الآخر فلا يؤذي جاره": (
        "Que celui qui croit en Allah et au Jour dernier ne fasse pas de tort à son voisin."
    ),
    "من كان يؤمن بالله واليوم الآخر فليصل رحمه": (
        "Que celui qui croit en Allah et au Jour dernier maintienne ses liens de parenté."
    ),
    "اتق الله حيثما كنت وأتبع السيئة الحسنة تمحها": (
        "Crains Allah où que tu sois, et fais suivre la mauvaise action d'une bonne, qui l'effacera."
    ),
    "اتق الله حيثما كنت": "Crains Allah où que tu sois.",
    "وأتبع السيئة الحسنة تمحها": "Fais suivre la mauvaise action d'une bonne, qui l'effacera.",
    "وخالق الناس بخلق حسن": "Et comporte-toi avec les gens avec un bon caractère.",
    # usually attributed to Umar, not to the Prophet
    "حاسبوا أنفسكم قبل أن تحاسبوا": "Demandez-vous des comptes avant qu'on ne vous en demande.",
    "وكونوا عباد الله إخوانا": "Soyez, ô serviteurs d'Allah, des frères.",
    # the end of a khutba
    "بارك الله لي ولكم في القرآن العظيم": "Qu'Allah nous bénisse, vous et moi, par le Coran immense.",
    "ونفعني وإياكم بما فيه من الآيات والذكر الحكيم": (
        "Et qu'Il nous fasse profiter, vous et moi, de ses versets et du Sage Rappel."
    ),
    "أقول قولي هذا وأستغفر الله العظيم لي ولكم": (
        "Je dis ces paroles et je demande pardon à Allah, l'Immense, pour moi et pour vous."
    ),
    "بارك الله لي ولكم": "Qu'Allah nous bénisse, vous et moi.",
    "وأستغفر الله العظيم لي ولكم": "Je demande pardon à Allah, l'Immense, pour moi et pour vous.",
    "فاستغفروه إنه هو الغفور الرحيم": "Demandez-Lui pardon : c'est Lui le Pardonneur, le Très Miséricordieux.",
    "اللهم اغفر للمسلمين والمسلمات والمؤمنين والمؤمنات الأحياء منهم والأموات": (
        "Ô Allah, pardonne aux musulmans et aux musulmanes, aux croyants et aux croyantes, vivants et morts."
    ),
    "اللهم اغفر للمسلمين والمسلمات": "Ô Allah, pardonne aux musulmans et aux musulmanes.",
    "الأحياء منهم والأموات": "aux vivants et aux morts.",
}  # fmt: skip

SENTENCES |= {arabic: french for arabic, french, _source in SAYINGS}
#: French of the pieces of verses among them -> reference: shown as what they are.
VERSES = {french: source.removeprefix("Coran ") for _arabic, french, source in SAYINGS if source.startswith("Coran ")}

#: Usable inside a longer sentence although they are short. The other short ones, and the ritual words, are only known
#: when nothing else is said with them: « whoever says "there is no god but Allah" enters Paradise » is one sentence.
_SHORT = {
    normalize(k)
    for k in (
        "أوصيكم ونفسي بتقوى الله",
        "إنما الأعمال بالنيات",
        "من غشنا فليس منا",
        "وكونوا عباد الله إخوانا",
        "وخالق الناس بخلق حسن",
        "اتق الله حيثما كنت",
        "وأتبع السيئة الحسنة تمحها",
        "المسلم أخو المسلم",
        "المؤمن للمؤمن كالبنيان",
        "كلكم راع وكلكم مسؤول",
        "وخير الهدي هدي محمد",
        "وشر الأمور محدثاتها",
        "وكل محدثة بدعة",
        "وكل بدعة ضلالة",
        "وكل ضلالة في النار",
        "بارك الله لي ولكم",
        *(arabic for arabic, _french, _source in SAYINGS),
    )
}
_RITUAL = {normalize("أشهد أن لا إله إلا الله")}
#: First word to be heard as it is: without it, the sentence is the end of several verses.
_EXACT = {normalize("فاستغفروه")}
#: Said in passing in the middle of a formula, without changing it.
_PASSING = {normalize(k) for k in ("تعالى", "وتعالى", "سبحانه", "سيدنا", "نبينا", "جل", "وعلا", "عز", "وجل", "تبارك")}
#: Before a formula, they make another sentence of it.
_NEGATIONS = {
    normalize(k) for k in ("لا", "ليس", "ليست", "ليسوا", "ما", "لم", "لن", "غير", "بل", "هل", "لو", "لولا", "أ")
}
_NEGATIONS |= {prefix + word for prefix in "وف" for word in _NEGATIONS}
_NEGATION_REACH = 3
GARBLED = 0.7  # share of the words of a sentence that belong to one formula
GARBLED_WORDS = 5
#: Letters the recogniser takes for one another, only ever inside a word: its first letter and its ending tell the
#: person, the number and the conjunction.
_ALIKE = [set(group) for group in ("سصث", "تط", "دض", "ضظ", "ذزظ", "هح", "حخ", "قك", "قغ", "عا")]

_BY_LENGTH = sorted(
    ((k, k.split(), french) for k, french in ((normalize(k), v) for k, v in SENTENCES.items())),
    key=lambda f: -len(f[1]),
)


def _same(heard: str, word: str) -> bool:
    """The same word, give or take one letter misheard inside it."""
    if heard == word or heard == word * 2:
        return True
    if {heard, word} == {"محمد", "محمدا"}:
        return True
    if len(word) < 4 or word in _EXACT or heard[0] != word[0] or heard[-1] != word[-1]:
        return False
    if len(heard) == len(word):
        wrong = [{a, b} for a, b in zip(heard, word, strict=True) if a != b]
        return len(wrong) == 1 and any(wrong[0] <= group for group in _ALIKE)
    long, short = sorted((heard, word), key=len, reverse=True)
    return len(long) == len(short) + 1 and any(
        long[i] == long[i - 1] and long[:i] + long[i + 1 :] == short for i in range(1, len(long))
    )


def _opens(heard: str, word: str) -> bool:
    """The first word: « and » or « so » before it changes nothing."""
    if _same(heard, word):
        return True
    if word in _EXACT:
        return False
    if heard in ("و" + word, "ف" + word) or word == "و" + heard:
        return True
    bare = word[1:] if word[0] in "وف" and len(word) > 3 else word
    return len(bare) >= 3 and any(_same(heard, prefix + bare) for prefix in ("", "و", "ف"))


def _match(words: list[str], at: int, parts: list[str]) -> int:
    """Where the formula said from `at` ends, 0 when a single word of it is missing, added or changed."""
    if not _opens(words[at], parts[0]):
        return 0
    n, k = at + 1, 1
    while k < len(parts):
        if n >= len(words):
            return 0
        if _same(words[n], parts[k]):
            k += 1
        elif words[n] not in _PASSING and (words[n] != words[n - 1] or words[n] in _NEGATIONS):
            return 0
        n += 1
    return n


def find(words: list[str], every: bool = False) -> list[tuple[int, int, str]]:
    """(first word, word after the last, French) of the formulas in `words` (normalised), in reading order. `every`
    adds those that must not be shown there: ritual words quoted in a sentence, formulas under a negation."""
    taken = [False] * len(words)
    found: list[tuple[int, int, str, bool]] = []
    for formula, parts, french in _BY_LENGTH:
        inside = formula in _SHORT or (len(parts) >= 5 and formula not in _RITUAL)
        for at in range(len(words)):
            end = 0 if taken[at] else _match(words, at, parts)
            if end and not any(taken[at:end]):
                taken[at:end] = [True] * (end - at)
                found.append((at, end, french, inside))
    found.sort()
    if every:
        return [(start, end, french) for start, end, french, _inside in found]
    whole = all(taken)
    shown = []
    refused = -1  # what a denied formula goes on with is denied too: « not every … is …, and every … »
    for start, end, french, inside in found:
        before = range(max(0, start - _NEGATION_REACH), start)
        denied = any(words[k] in _NEGATIONS and not taken[k] for k in before) or words[end : end + 1] == ["الا"]
        if denied or start == refused:
            refused = end
        elif inside or whole:
            shown.append((start, end, french))
    return shown


def garbled(words: list[str]) -> bool:
    """These words are nearly all those of one known sentence, without being it: badly heard, or cut. The machine would
    invent the rest, and it is somebody's word that would be changed."""
    if len(words) < GARBLED_WORDS:
        return False
    return any(
        sum(any(_same(word, part) for part in parts) for word in words) >= GARBLED * len(words)
        for formula, parts, _french in _BY_LENGTH
        if len(parts) >= GARBLED_WORDS
    )
