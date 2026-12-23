"""A cheap look at a machine translation before it is shown: better nothing on the screen than a sentence that says the
opposite, or that puts in somebody's mouth what was not said.

It compares what can be compared without understanding: negations, who is named, length. It cannot see a wrong word, so
a sentence that passes is not a right one. Words only, a few microseconds.
"""

from __future__ import annotations

import re

from ..pipeline.arabic import normalize

#: French words for one Arabic word. On 180 sentences of real sermons: 1.0 to 2.7, and the few below 0.9 were wrong.
MIN_RATIO = 0.9
MAX_RATIO = 3.2
MIN_WORDS = 5  # shorter Arabic: the ratio means nothing

#: Said after a name and taken out before translating: not to be counted.
_RESPECT = re.compile(
    r"صلي الله (?:تعالي )?عليه(?: و?اله)?(?: وصحبه)?(?: وسلم)?|علي\S* (?:الصلاه و ?)?السلام|رضي الله عن\S+|"
    r"سبحانه وتعالي|تبارك وتعالي|عز وجل|جل وعلا"
)
#: « ما » is left out: it is as often « what » as « not ».
_NO_AR = re.compile(r"(?:^| )[وفا]?(?:لا|لم|لن|ليس|ليست|لسنا|لست|ليسوا|غير|بدون|دون|بلا|الا|لولا|عدم|سوي)(?= |$)")
#: A negation in Arabic, not in French: « still », « must », « surely ».
_NOT_NO_AR = re.compile(r"(?:^| )[وف]?لا ?(?:يزال|تزال|زال|زالت|بد|شك|سيما)(?= |$)")
_MA_AR = re.compile(r"(?:^| )[وف]?ما(?= )")
_NO_FR = re.compile(
    r"\b(?:ne|pas|non|ni|sans|jamais|aucune?|rien|nul(?:le)?|personne|sauf|excepté|hormis|sinon|plutôt|seule?s?|seulement|"
    r"uniquement|dépourvue?s?|contrairement|autre)\b|\bn['’]|\b(?:in|im|ir|il)[a-zé]{4,}|\b(?:éviter|empêche|interdi|refus)",
    re.I,
)
_NOT_FR = re.compile(r"\b(?:ne|n['’])(?=\s?\w).{1,40}?\b(?:pas|jamais|aucune?|rien)\b", re.I)

_ALLAH_AR = re.compile(
    r"(?:الله|لله|اللهم|بالله|تالله)(?= |$)|(?:^| )[وفبل]*(?:ال)?(?:رب|ربي|ربنا|ربك|ربكم|ربه|ربها|ربهم|يارب|اله|الهي|المولي|الخالق|"
    r"الرحمن|الرحيم|سبحانه|الحق|الاله|الرب|حي|قيوم)(?= |$)"
)
_ALLAH_FR = re.compile(r"\b(?:Allah|Dieu|Seigneur)\b")
_PROPHET_AR = re.compile(r"نبي|رسول|رسل|محمد|حبيب|مصطفي|مبعوث|انبياء|احمد")
_PROPHET_FR = re.compile(r"\b(?:Proph[èe]te|Messager|Envoyé|Muhammad|Mohammed|Mahomet)\b")
_SAID_AR = re.compile(r"قال|قول|يقول|قل|حديث|روي|روا|ذكر|اخبر|حدث|سال|امر|اوصي|كلام|وصف|نادي|وعد")
_SAID_FR = re.compile(
    r"\b(?:Allah|Dieu|Seigneur|Proph[èe]te|Messager)\b[^.;:]{0,25}\b(?:a dit|dit|disait|déclare|a déclaré)\b"
)
#: Said of nobody without the Arabic word for it: « son créateur » of the Prophet, « mon père » for « mon Seigneur ».
_ONLY_IF = (
    (re.compile(r"\bcréateur\b", re.I), re.compile(r"خالق|باري|فاطر|بديع|خلق الله")),
    (
        re.compile(r"\b(?:mon|notre|ton) (?:père|papa)\b", re.I),
        re.compile(r"(?:^| )[وفيا]*(?:ال)?(?:اب|ابي|ابت|ابونا|ابانا|ابوك|ابيك|والد\S*)(?= |$)"),
    ),
    (re.compile(r"\bmon (?:fils|enfant)\b", re.I), re.compile(r"بني|ابني|ولدي")),
    (re.compile(r"\bamante?s?\b", re.I), re.compile(r"عشيق|عاشق")),
)
_PROPHET = r"(?:(?:le|au|du|notre|son) )*(?:maître,? )?(?:(?:le|au) )?(?:Proph[èe]te|Messager|Envoyé|Muhammad|Mohammed)"
#: Never right, whatever was heard: a prayer to the Prophet, what only Allah does, a hadith that says it is authentic.
_NEVER = (
    re.compile(rf"\bpri(?:ère|er|ez|ons)s? (?:envers|vers|à|au) ?{_PROPHET}"),
    re.compile(rf"\b{_PROPHET}\b[^.;:«]{{0,60}}\b(?:a|qui a) (?:envoyé|créé|révélé|pardonné)\b"),
    re.compile(rf"\b{_PROPHET}\b[^.;:]{{0,30}}\ba dit\s*:\s*[«\"“]?\s*(?:Le|Ce) hadith\b"),
)
#: An invocation that calls nobody has lost its meaning, often the opposite of what was asked.
_CALLED_AR = re.compile(r"(?:^| )(?:اللهم|يارب|امين|يا رب)(?= |$)")
_CALLED_FR = re.compile(r"\b(?:Allah|Dieu|Seigneur|protège|préserve|accorde|pardonne|aide|guide)", re.I)

#: The speech of Morocco and Algeria: neither the recogniser nor the translator knows it, both invent.
_DARIJA = re.compile(
    r"(?:^| )[وفب]?(?:ديال\S*|دياول\S*|شنو|شنوا|اشنو|اش|علاش|كيفاش|فين|واش|باش|بزاف|دابا|خسك|خصك|خصنا|خاصك|راك|راه|خسني|"
    r"غادي|كنقول\S*|هادشي|حيت|ماشي|والو|مزيان|بغيت\S*|بغا|نتا|نتوما|حنا|هاذ|هذ|ما\S{3,}ش|نديرو|منديرو)(?= |$)"
)

#: Arabic letters -> consonants of a French transcription, to tell a name that was heard from one that was invented.
_SOUND = {
    "ب": "b", "ت": "t", "ث": "t", "ج": "j", "ح": "h", "خ": "k", "د": "d", "ذ": "d", "ر": "r", "ز": "z", "س": "s", "ش": "s",
    "ص": "s", "ض": "d", "ط": "t", "ظ": "z", "ع": "", "غ": "g", "ف": "f", "ق": "k", "ك": "k", "ل": "l", "م": "m", "ن": "n",
    "ه": "h", "و": "", "ي": "", "ا": "", "ء": "",
}  # fmt: skip
_NAME = re.compile(r"(?<![.!?…:«»\"“] )(?<!^)(?<![\w'’-])(?:[dlDL]['’])?([A-ZÉÈÂÎ][a-zéèêâîïôûç]{2,})")
#: Written with a capital in French, or not transcribed from the Arabic: they need no trace of their letters.
_KNOWN = re.compile(
    r"^(?:Allah|Dieu|Seigneur|Lui|Son|Ses|Toi|Ton|Tes|Très|Tout|Puissant|Majestueux|Exalté|Glorieux|Généreux|Noble|Vivant|Subsistant|Miséricordieux|Créateur|Livre|Sunna|Coran|Prophète|"
    r"Messager|Envoyé|Muhammad|Mohammed|Islam|Jour|Résurrection|Jugement|Dernier|Rétribution|Paradis|Enfer|Feu|Compagnons|"
    r"Califes?|Suivants|Imam|Hadiths?|Sahihs?|Ramadan|Rajab|Chaabane|Firdaws|Seul|Unique|Louange|Majesté|Terre|Vendredi|Zakat|"
    r"Satan|Moïse|Jésus|Abraham|Ibrahim|Noé|Joseph|Marie|Jean|David|Salomon|Adam|Ève|Pharaon|Gabriel|Mecque|Médine|Kaaba|"
    r"Jérusalem|Messie|Amen|Saint|Sage|Clément|Pardonneur|Omniscient|Ô|Que)$"
)


def _skeleton(word: str) -> str:
    word = word.lower().translate(str.maketrans("éèêâîïôûç", "eeeaiiouc"))
    for a, b in (("dh", "d"), ("th", "t"), ("kh", "k"), ("gh", "g"), ("ch", "s"), ("sh", "s"), ("dj", "j"), ("ou", ""), ("q", "k"),
                 ("c", "k"), ("v", "f"), ("p", "b"), ("x", "ks")):  # fmt: skip
        word = word.replace(a, b)
    return re.sub(r"(.)\1", r"\1", re.sub(r"[aeiouyw]", "", word))


def _invented_name(arabic: str, french: str) -> bool:
    heard = [re.sub(r"(.)\1", r"\1", "".join(_SOUND.get(c, "") for c in w)) for w in arabic.split()]
    joined = "".join(heard)
    for name in _NAME.findall(french):
        wanted = _skeleton(name).replace("h", "")
        if not _KNOWN.match(name) and wanted and wanted not in joined.replace("h", ""):
            return True
    return False


def doubtful(source: str, french: str) -> str:
    """Why the French of `source` (Arabic, as heard) should not be shown, in one word, or ""."""
    arabic = normalize(source)
    words = len(_RESPECT.sub(" ", arabic).split())
    said = len(re.findall(r"[^\W\d_]+", french))
    if _DARIJA.search(arabic):
        return "dialect"
    if words >= MIN_WORDS and not MIN_RATIO <= said / words <= MAX_RATIO:
        return "length"
    if _NO_AR.search(_NOT_NO_AR.sub(" ", arabic)) and not _NO_FR.search(french):
        return "negation lost"
    if _NOT_FR.search(french) and not _NO_AR.search(arabic) and not _MA_AR.search(arabic):
        return "negation added"
    if _PROPHET_FR.search(french) and not _PROPHET_AR.search(arabic):
        return "attribution"
    if _ALLAH_FR.search(french) and not _ALLAH_AR.search(arabic):
        return "attribution"
    if _SAID_FR.search(french) and not _SAID_AR.search(arabic):
        return "attribution"
    if any(shown.search(french) and not heard.search(arabic) for shown, heard in _ONLY_IF):
        return "attribution"
    if any(wrong.search(french) for wrong in _NEVER):
        return "attribution"
    if _CALLED_AR.search(arabic) and not _CALLED_FR.search(french):
        return "invocation"
    if _invented_name(arabic, french):
        return "name"
    return ""
