"""Sentences said in nearly every khutba, translated by hand: the opening, the call to prayer, well-known hadiths, the
closing invocations. They are said fast or chanted, so they are heard badly and translated worse, and they are the
ones everybody in the room knows. Recognised with a few misheard letters, inside a longer sentence too.
"""

from __future__ import annotations

from rapidfuzz import fuzz

from ..pipeline.arabic import normalize
from ..pipeline.verses import FORM_NORM

MATCH = 80.0  # on the letters of the whole formula
SHORT_MATCH = 90.0  # three words: one of them misheard makes another sentence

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
    "من يهده الله فلا مضل له ومن يضلل فلا هادي له": (
        "Celui qu'Allah guide, nul ne peut l'égarer ; celui qu'Il égare, nul ne peut le guider."
    ),
    "أشهد أن لا إله إلا الله وحده لا شريك له": "J'atteste qu'il n'y a de divinité qu'Allah, Seul, sans associé.",
    "وأشهد أن محمدا عبده ورسوله": "J'atteste que Muhammad est Son serviteur et Son messager.",
    "أشهد أن محمدا رسول الله": "J'atteste que Muhammad est le messager d'Allah.",
    "فإن أصدق الحديث كتاب الله وخير الهدي هدي محمد صلى الله عليه وسلم": (
        "La parole la plus véridique est le Livre d'Allah, et la meilleure guidée est celle de Muhammad ﷺ."
    ),
    "وشر الأمور محدثاتها وكل محدثة بدعة": (
        "Les pires choses sont les nouveautés, et toute nouveauté est une innovation."
    ),
    "وكل بدعة ضلالة وكل ضلالة في النار": (
        "Toute innovation est un égarement, et tout égarement mène au Feu."
    ),
    "أوصيكم ونفسي بتقوى الله": "Je vous recommande, ainsi qu'à moi-même, la crainte pieuse d'Allah.",
    # the call to prayer, just before the khutba and after it
    "الله أكبر الله أكبر": "Allah est le Plus Grand.",
    "حي على الصلاة": "Venez à la prière.",
    "حي على الفلاح": "Venez à la réussite.",
    "قد قامت الصلاة": "La prière va commencer.",
    "لا إله إلا الله": "Il n'y a de divinité qu'Allah.",
    # hadiths
    "إنما الأعمال بالنيات وإنما لكل امرئ ما نوى": (
        "Les actes ne valent que par les intentions, et chacun n'a que ce dont il a eu l'intention."
    ),
    "من غشنا فليس منا": "Celui qui nous trompe n'est pas des nôtres.",
    "لا يؤمن أحدكم حتى يحب لأخيه ما يحب لنفسه": (
        "Aucun de vous n'est vraiment croyant tant qu'il n'aime pas pour son frère ce qu'il aime pour lui-même."
    ),
    "ألا وإن في الجسد مضغة إذا صلحت صلح الجسد كله": (
        "Il y a dans le corps un morceau de chair : s'il est sain, tout le corps est sain ;"
    ),
    "ألا وإن في الجسد مضغة": "Il y a dans le corps un morceau de chair :",
    "ألا وهي القلب": "c'est le cœur.",
    "وإذا فسدت فسد الجسد كله": "et s'il est corrompu, tout le corps est corrompu.",
    "المسلم من سلم المسلمون من لسانه ويده": (
        "Le musulman est celui dont la langue et la main épargnent les musulmans."
    ),
    "المسلم أخو المسلم لا يظلمه": "Le musulman est le frère du musulman : il ne l'opprime pas.",
    "المؤمن للمؤمن كالبنيان يشد بعضه بعضا": (
        "Le croyant est pour le croyant comme un édifice dont les parties se soutiennent l'une l'autre."
    ),
    "كلكم راع وكلكم مسؤول عن رعيته": "Chacun de vous est un berger, et chacun est responsable de son troupeau.",
    "من كان يؤمن بالله واليوم الآخر فليقل خيرا أو ليصمت": (
        "Que celui qui croit en Allah et au Jour dernier dise du bien ou se taise."
    ),
    "اتق الله حيثما كنت وأتبع السيئة الحسنة تمحها": (
        "Crains Allah où que tu sois, et fais suivre la mauvaise action d'une bonne, qui l'effacera."
    ),
    "وخالق الناس بخلق حسن": "Et comporte-toi avec les gens avec un bon caractère.",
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
    "فاستغفروه إنه هو الغفور الرحيم": "Demandez-Lui pardon : c'est Lui le Pardonneur, le Très Miséricordieux.",
    "اللهم اغفر للمسلمين والمسلمات والمؤمنين والمؤمنات الأحياء منهم والأموات": (
        "Ô Allah, pardonne aux musulmans et aux musulmanes, aux croyants et aux croyantes, vivants et morts."
    ),
    "اللهم اغفر للمسلمين والمسلمات": "Ô Allah, pardonne aux musulmans et aux musulmanes.",
    "الأحياء منهم والأموات": "aux vivants et aux morts.",
}  # fmt: skip
#: Said after the Prophet's name: `honorifics` writes ﷺ there.
_BLESSING = normalize("صلى الله عليه وسلم")
FIXED: dict[str, str] = {**FORM_NORM, **{normalize(k): v for k, v in SENTENCES.items()}, _BLESSING: ""}
#: Longest first: a formula often opens another one.
_BY_LENGTH = sorted(((k, k.split(), v) for k, v in FIXED.items() if v), key=lambda f: -len(f[1]))


def find(words: list[str]) -> list[tuple[int, int, str]]:
    """(first word, word after the last, French) of the formulas in `words` (normalised), in reading order."""
    taken = [False] * len(words)
    found = []
    for formula, parts, french in _BY_LENGTH:
        n = len(parts)
        limit = SHORT_MATCH if n <= 4 else MATCH
        best = (limit, 0, 0)
        for size in (n, n - 1, n + 1) if n > 4 else (n,):
            for at in range(len(words) - size + 1):
                if any(taken[at : at + size]):
                    continue
                score = fuzz.ratio(formula, " ".join(words[at : at + size]))
                if score > best[0] or (score == best[0] and not best[2]):
                    best = (score, at, at + size)
        _score, start, end = best
        if end:
            taken[start:end] = [True] * (end - start)
            found.append((start, end, french))
    return sorted(found)
