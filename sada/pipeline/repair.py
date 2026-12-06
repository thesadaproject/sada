"""Passes de reprise d'une transcription : boucles, arabe translittéré, hallucinations écartées.

La décision — quel passage reprendre, et quand remplacer le texte — ne dépend pas du moteur.
Un `Engine` sait trois choses : extraire une plage d'audio, la retranscrire, et dire si elle est
muette. Le local passe un faster-whisper et un tableau numpy ; le distant, ffmpeg et une API
compatible OpenAI. Tout le reste est ici, partagé : c'est la même politique des deux côtés,
seules les plages concernées changent de main.

Un moteur expose :

    chunk(start, end)                 -> plage d'audio, ou None si elle est trop courte
    transcribe(chunk, *, language, temperatures, compression_ratio_threshold)
                                      -> [{"text", "avg_logprob", "start", "end", "words"}]
                                         (temps relatifs à la plage, mots `{"w", "s", "e"}`)
    detect_language(chunk)            -> ("ar", 0.9) ou None si le moteur ne sait pas
    silent(start, end)                -> True (plage muette), False (parole), None (inconnu)

Les deux passes sont indépendantes et s'appliquent dans cet ordre : `redo_loops` (une boucle
recouvre souvent de la parole française : rien n'est imposé), puis `recover_arabic` (arabe forcé,
avec vérification que le résultat est bien de l'arabe).

Sur du silence, Whisper n'écrit pas du vide : il recopie des génériques de sous-titres
(« ترجمة نانسي قنقر », « Sous-titres réalisés par… »). `without_hallucinations` les écarte de la
transcription initiale, et aucune reprise ne peut les réintroduire (`invented`) : une reprise
hallucinée n'est jamais acceptée, le segment d'origine est gardé.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from typing import Any, Protocol, runtime_checkable

from ..i18n import _
from ..text import arabic_ratio
from .language import TRANSLIT_SURE, translit_ratio

SUSPECT_LOGPROB = -0.75  # en dessous : le moteur doute, souvent une citation arabe rendue en français
DETECT_MIN_PROB = 0.55  # probabilité minimale pour croire `detect_language` quand il dit « ar »
RETRY_MARGIN = 0.05  # l'arabe doit être plus probable que le français de ce petit écart
TRANSLIT_SUSPECT = 0.35  # part des mots en arabe translittéré : passage à retranscrire
RETRY_MAX = 40  # plafond de plages reprises par session (coût borné : CPU local, minutes d'API)
MERGE_GAP_S = 6.0  # deux passages suspects séparés de moins que ça forment une seule plage
MAX_RANGE_S = 180.0  # une plage plus longue est découpée : un envoi reste court
FRENCH_RETRY_MAX = 80  # ranges listened to for `recover_french`: one cheap detection each
FRENCH_RANGE_MAX_S = 25.0  # language detection hears the first 30 s of a range: keep ranges under that
FRENCH_MIN_LOGPROB = -0.5  # French text less likely than this is not worth replacing the Arabic
FRENCH_MIN_COMMON = 0.4  # share of common French words: phonetic French written for Arabic has few
FRENCH_CONTEXT_S = 120.0  # French is retried only near French speech (a fully Arabic course pays nothing)
FRENCH_COVERAGE = 0.8  # a neighbour is dropped only if the new text covers this share of its time
LOOP_RETRY_MAX = 10  # plafond de boucles reprises (une boucle est rare, mais coûteuse à distance)
LOOP_RETRY_MAX_LOCAL = 40  # en local une reprise ne coûte que du GPU : le dars du 11/11 en comptait 22

NO_SPEECH_MAX = 0.6  # seuil de Whisper : au-delà, la fenêtre est jugée sans parole
COMPRESSION_MAX = 2.4  # au-delà, le texte se répète (boucle) au lieu de transcrire
COMPRESSION_MIN_CHARS = 20  # en dessous, le taux de compression ne veut rien dire
SILENT_DB = -50.0  # seuil de niveau : en dessous, `silencedetect` ne trouve pas de voix


@runtime_checkable
class Engine(Protocol):
    """Ce qu'une passe de reprise demande au moteur de transcription."""

    def chunk(self, start: float, end: float) -> Any: ...

    def transcribe(
        self,
        chunk,
        *,
        language: str | None = None,
        temperatures: tuple[float, ...] = (0.0,),
        compression_ratio_threshold: float | None = None,
    ) -> list[dict]: ...

    def detect_language(self, chunk) -> tuple[str, float] | None: ...

    def silent(self, start: float, end: float) -> bool | None: ...


# --------------------------------------------------------------------------- hallucinations

# Formules que Whisper recopie quand il n'entend rien (silence, musique, générique de fin) :
# elles viennent du corpus d'entraînement, pas de la khutba. Comparées après normalisation
# (diacritiques, casse, ponctuation), « اشتركوا في القناة » et « اشتركوا في القناه » sont la
# même formule. On n'y met que des formules entières : « abonnez-vous » ou « merci » se disent
# aussi dans un discours.
BOILERPLATE = (
    # arabe : génériques de sous-titres et appels à s'abonner
    "ترجمة نانسي قنقر",
    "ترجمة نانسي",
    "اشتركوا في القناة",
    "اشترك في القناة",
    "اشتركوا في قناتنا",
    "لا تنسوا الاشتراك في القناة",
    "شكرا على المشاهدة",
    "شكرا لكم على المشاهدة",
    # français : Amara et formules de fin de vidéo
    "sous-titres réalisés par la communauté d'amara.org",
    "sous-titres réalisés par amara.org",
    "sous-titres par amara.org",
    "amara.org",
    "merci d'avoir regardé",
    "merci d'avoir regardé cette vidéo",
    "abonnez-vous à la chaîne",
    # anglais
    "thanks for watching",
    "thank you for watching",
    "please subscribe to the channel",
    "subscribe to the channel",
    "subscribe to my channel",
    "subtitles by the amara.org community",
)

_AR_MARKS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]")
_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})
_NOT_WORD = re.compile(r"[\W_]+", re.UNICODE)


def normalise(text: str) -> str:
    """Texte comparable : sans diacritiques, sans ponctuation, en minuscules.

    Les variantes d'écriture sont ramenées à une forme unique (`أ` -> `ا`, `ة` -> `ه`), ce qui fait
    tomber les graphies d'une même formule de générique sur la même chaîne.
    """
    decomposed = unicodedata.normalize("NFKD", text or "")
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    plain = _AR_MARKS.sub("", plain).translate(_FOLD).casefold()
    return _NOT_WORD.sub(" ", plain).strip()


_BOILERPLATE = tuple(normalise(phrase) for phrase in BOILERPLATE)


def is_boilerplate(text: str) -> bool:
    """Le texte est (ou contient) une formule de générique connue de Whisper."""
    normalised = normalise(text)
    if not normalised:
        return False
    return any(phrase in normalised for phrase in _BOILERPLATE)


def _no_speech(seg: dict) -> bool:
    """`no_speech_prob` renvoyé par l'API : Whisper n'entend pas de parole dans la fenêtre."""
    probability = seg.get("no_speech_prob")
    return probability is not None and float(probability) >= NO_SPEECH_MAX


def _compressed(seg: dict) -> bool:
    """`compression_ratio` : le texte se répète, c'est une boucle et non une phrase."""
    ratio = seg.get("compression_ratio")
    text = (seg.get("text") or "").strip()
    return ratio is not None and len(text) >= COMPRESSION_MIN_CHARS and float(ratio) >= COMPRESSION_MAX


def invented(seg: dict, engine: Engine | None = None) -> bool:
    """Le texte de ce segment a-t-il été inventé plutôt que transcrit ?

    Trois témoins : une formule de générique, une fenêtre que la mesure dit muette, ou les
    scores du fournisseur (`no_speech_prob`, `compression_ratio`). Un moteur qui ne sait pas
    mesurer une plage (`silent` -> None) ne fait pas pencher la décision.
    """
    if is_boilerplate(seg.get("text") or "") or _no_speech(seg) or _compressed(seg):
        return True
    if engine is None:
        return False
    try:
        return engine.silent(float(seg.get("start", 0.0)), float(seg.get("end", 0.0))) is True
    except Exception:  # noqa: BLE001 — une mesure ratée ne doit pas éliminer un segment
        return False


PROMPT_ECHO_MIN_WORDS = 6  # below this a piece of the prompt may really be said ("Allah subhanahu wa ta'ala")
PROMPT_ECHO_SIMILARITY = 0.9  # near-identity (not substring) with the prompt, its start or its end
ECHO_NO_SPEECH = 0.3  # a prompt recited over a window the engine finds nearly speechless
ECHO_LOGPROB = -0.8  # ... or that it is unsure of
REPEAT_RUN_MAX = 3  # a speaker repeats a sentence three times; four in a row, without a pause, is a loop
REPEAT_SHORT_WORDS = 4  # fewer words: a formula (dhikr, takbir, "Amin"), said many times for real
REPEAT_SHORT_RUN_MAX = 10  # ... so it needs a much longer run, unless the engine itself flags a loop
REPEAT_GAP_S = 0.5  # repeats further apart than this were separated by a pause: a speaker, not a loop


def _doubtful(seg: dict | None) -> bool:
    """Independent sign that the engine invented the text: no speech, low likelihood, loop, chunk edge."""
    if not seg:
        return False
    logprob = seg.get("avg_logprob")
    return bool(
        seg.get("chunk_edge")
        or float(seg.get("no_speech_prob") or 0.0) >= ECHO_NO_SPEECH
        or (logprob is not None and float(logprob) <= ECHO_LOGPROB)
        or float(seg.get("compression_ratio") or 0.0) >= COMPRESSION_MAX
    )


def _similar(a: list[str], b: list[str]) -> bool:
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= PROMPT_ECHO_SIMILARITY


def echoes_prompt(text: str, prompt: str, seg: dict | None = None) -> bool:
    """Whether the text copies the prompt sent to the engine instead of the speech.

    On an inaudible passage or at the end of a chunk Whisper recites its prompt ("Allah, hadith,
    sourate, Coran."). The text must be nearly identical (after normalisation) to the whole prompt,
    or to its start or its end; a substring is not enough: "Le Prophète ﷺ a dit : « إنما الأعمال
    بالنيات »" or "Donc l'auteur dit dans le poème" are real sentences that the prompt happens to
    contain. The whole prompt is an echo by itself; its start or end also needs a sign of
    hallucination on `seg` (`_doubtful`: no speech, low likelihood, loop, edge of a chunk).
    """
    heard, given = normalise(text).split(), normalise(prompt).split()
    if not heard or not given:
        return False
    if len(heard) >= PROMPT_ECHO_MIN_WORDS and _similar(heard, given):
        return True
    if len(heard) < PROMPT_ECHO_MIN_WORDS or len(heard) >= len(given) or not _doubtful(seg):
        return False
    return _similar(heard, given[: len(heard)]) or _similar(heard, given[-len(heard) :])


def pieces_echo_prompt(pieces: list[dict], prompt: str) -> bool:
    """A retry piece recites the prompt (first and last pieces sit at the edge of the range)."""
    if not prompt:
        return False
    last = len(pieces) - 1
    return any(
        echoes_prompt(piece.get("text") or "", prompt, {**piece, "chunk_edge": i in (0, last)})
        for i, piece in enumerate(pieces)
    )


def _chained(a: dict, b: dict) -> bool:
    """`b` follows `a` without a pause, or the engine flags one of them as a loop."""
    gap = float(b.get("start", 0.0)) - float(a.get("end", 0.0))
    return gap <= REPEAT_GAP_S or _compressed(a) or _compressed(b)


def _is_loop_run(run: list[dict]) -> bool:
    """Whether identical consecutive segments are an engine loop and not a speaker."""
    if not run:
        return False
    words = len((run[0].get("text") or "").split())
    flagged = any(_compressed(seg) for seg in run)
    if words < REPEAT_SHORT_WORDS and not flagged:
        # "سبحان الله" x3, "Allahu akbar" x5, "Amin" x3: dhikr, takbir, answers of the congregation
        return len(run) > REPEAT_SHORT_RUN_MAX
    return len(run) > REPEAT_RUN_MAX or (flagged and len(run) > 2)


def collapse_repeats(segs: list[dict], *, log=print) -> list[dict]:
    """Keeps a single copy of a sentence looping: the same text, chained without a pause.

    "tu peux pas sauter" x4 or a lone "et" x40 is an engine loop, not a speaker: each repeated
    segment took a subtitle timestamp and a translation for nothing. Short formulas (under
    `REPEAT_SHORT_WORDS` words) are left alone up to `REPEAT_SHORT_RUN_MAX` copies, and repeats
    separated by a pause are a speaker. The copy kept extends to the end of the last duplicate.
    """
    out: list[dict] = []
    run: list[dict] = []

    def flush() -> None:
        if _is_loop_run(run):
            log(
                _(
                    "  repeated text discarded at {seconds:.1f}s: {heard} (x{count})",
                    seconds=float(run[0]["start"]),
                    heard=(run[0].get("text") or "")[:60],
                    count=len(run),
                )
            )
            out.append({**run[0], "end": max(float(seg["end"]) for seg in run)})
        else:
            out.extend(run)

    for seg in segs:
        key = normalise(seg.get("text") or "")
        if run and key and key == normalise(run[0].get("text") or "") and _chained(run[-1], seg):
            run.append(seg)
            continue
        flush()
        run = [seg]
    flush()
    return out


def without_hallucinations(
    segs: list[dict], *, engine: Engine | None = None, log=print, prompt: str = ""
) -> list[dict]:
    """Écarte de la transcription ce que le moteur a inventé (voir `invented`).

    Un générique sur 30 s de silence ne doit ni partir en sous-titres ni être proposé à une
    reprise : le retirer est la seule façon de ne pas le voir revenir. With the `prompt` sent to
    the engine, a segment that copies it is discarded too, and a sentence looping is reduced to
    one copy.
    """
    kept: list[dict] = []
    for seg in segs:
        if invented(seg, engine) or (prompt and echoes_prompt(seg.get("text") or "", prompt, seg)):
            log(
                _(
                    "  hallucination discarded at {seconds:.1f}s: {heard}",
                    seconds=float(seg.get("start", 0.0)),
                    heard=(seg.get("text") or "")[:60],
                )
            )
            continue
        kept.append(seg)
    for seg in kept:
        seg.pop("chunk_edge", None)  # a working mark of `remote.merge`, not part of the transcript
    return collapse_repeats(kept, log=log)


# --------------------------------------------------------------------------- signaux


def is_loop(text: str) -> bool:
    """Boucle de répétition (« al-kufr, al-kufr, al-kufr… ») : un mot recopié sur tout le segment."""
    words = [w.strip('.,;:!?«»"()').lower() for w in (text or "").split()]
    words = [w for w in words if w]
    return len(words) >= 5 and len(set(words)) / len(words) <= 0.3


def looks_suspect(seg: dict) -> bool:
    """Segment français sur le papier, mais probablement un passage arabe mal transcrit.

    Un Whisper multilingue décide de la langue de chaque fenêtre de 30 s : une citation du Coran
    dans une khutba française s'écrit en français incohérent (« ce qu'on appelle aran »). Trois
    signaux peu coûteux : texte déjà arabe (rien à faire), probabilité moyenne basse, ou longue
    plage avec très peu de mots. Seuls les segments qui passent ce filtre paient une détection.
    """
    text = (seg.get("text") or "").strip()
    if not text or arabic_ratio(text) > 0.3 or is_loop(text):
        return False
    if (seg.get("end", 0.0) - seg.get("start", 0.0)) < 0.6:
        return False
    if len(text.split()) >= 3 and translit_ratio(text) >= TRANSLIT_SUSPECT:
        return True
    lp = seg.get("avg_logprob")
    if lp is None or lp < SUSPECT_LOGPROB:
        return True
    words = text.split()
    return (float(seg.get("end", 0.0)) - float(seg.get("start", 0.0))) >= 3.0 and len(words) <= 4


def _sure(seg: dict) -> bool:
    """Arabe écrit en lettres latines : la langue est connue, ni détection ni écart de probabilité."""
    text = (seg.get("text") or "").strip()
    return len(text.split()) >= 3 and arabic_ratio(text) <= 0.5 and translit_ratio(text) >= TRANSLIT_SURE


def _silent(engine: Engine, seg: dict) -> bool:
    """Plage mesurée muette par le moteur (`None` : il ne sait pas, la reprise reste possible)."""
    try:
        return engine.silent(float(seg.get("start", 0.0)), float(seg.get("end", 0.0))) is True
    except Exception:  # noqa: BLE001 — une mesure ratée ne doit pas empêcher la reprise
        return False


def _thin(seg: dict) -> bool:
    """Longue plage presque sans mots : le moteur a perdu la parole (ou hallucine un générique)."""
    text = (seg.get("text") or "").strip()
    return arabic_ratio(text) <= 0.3 and (seg.get("end", 0.0) - seg.get("start", 0.0)) >= 3.0 and len(text.split()) <= 4


def _candidate(seg: dict, *, arabic_sermon: bool, strict: bool = False) -> bool:
    """Ce segment mérite-t-il une reprise en arabe forcé ?

    Dans un discours arabe, seuls les passages qui ne sont pas déjà en écriture arabe sont
    candidats : le reste est correct. Dans un discours français, tous les passages suspects le
    sont (citations du Coran rendues en français incohérent). In `strict` mode only what is
    written in Latin letters or in two scripts is a candidate: shaky French is not Arabic, and
    forced Arabic would only turn it into invented Arabic.
    """
    text = (seg.get("text") or "").strip()
    if not text or is_loop(text) or arabic_ratio(text) > 0.95:
        return False
    if seg.get("mixed_ar"):
        return True
    words = text.split()
    if len(words) >= 3 and arabic_ratio(text) <= 0.9 and translit_ratio(text) >= TRANSLIT_SURE:
        return True
    # deux écritures dans le même segment : la coupure a mélangé l'arabe et sa translittération
    if len(words) >= 4 and 0.3 < arabic_ratio(text) < 0.95 and translit_ratio(text) >= 0.15:
        return True
    if strict:
        return False
    if looks_suspect(seg):
        return True
    return arabic_sermon and _thin(seg)


# --------------------------------------------------------------------------- segments mixtes

# Mots français courants : un mot qui n'en fait pas partie, sans accent ni apostrophe française,
# est « non français » pour `split_mixed`. La liste est volontairement large côté français.
_FR_COMMON = frozenset(
    """a à au aux avec ce ces cet cette ceux celui celle ça ca c'est car ce-que comme comment dans de des du
    donc dont elle elles en et être est sont était sera été eux il ils je j'ai la le les leur leurs lui là
    ma mais me même mes moi mon ne ni non nos notre nous on ou où par pas pour pourquoi qu que quel quelle quels
    qui quoi sa se ses si son sur ta te tes toi ton tu un une vos votre vous y oui d'accord alors aussi bien
    cela celà chaque chez déjà encore enfin entre jamais jusqu'à là parce peu plus puis quand sans sous tout
    tous toute toutes très trop tant voilà voici fait faire dit dire disent dis vient viennent va vont veut
    veulent peut peuvent doit doivent faut avoir a ont avons avez avait ai as été fois jour jours homme gens
    personne personnes chose choses temps monde prière prier prières certains certaines autre autres même
    ici ainsi après avant pendant depuis contre vers selon malgré donc or ensuite premier première deux trois
    quatre cinq dieu allah seigneur prophète musulman musulmans croyants parole mot mots sens verset versets
    rien quelque quelqu'un souvent toujours maintenant aujourd'hui hier demain exemple travail travaille travailler
    justifie justifier faux vrai juste""".split()
)
_FR_STRIP = '.,;:!?«»"()…'
MIXED_MIN_RUN = 4  # mots non français d'affilée pour couper un segment mixte
MIXED_MIN_LOGPROB = -0.6  # une citation isolée n'a pas de référence fiable : seuil absolu
MIXED_MIN_S = 6.0  # un segment plus court n'est pas coupé : Whisper n'y mélange pas deux langues


def _non_french(word: str) -> bool:
    w = word.strip(_FR_STRIP).lower().replace("’", "'")
    if not w or w.isdigit():
        return False
    if w in _FR_COMMON or re.search(r"[éèêëàâîïôùûüç]", w) or re.match(r"^(?:l|d|j|n|s|m|t|c|qu|jusqu)'", w):
        return False
    return True


def split_mixed(segs: list[dict]) -> int:
    """Isole dans un long segment français une citation arabe écrite en lettres latines.

    Une API qui renvoie des fenêtres de 30 s met « fawaylu li musalli, alladina… » et la phrase
    française qui suit dans le même segment : la part de translittération reste sous le seuil et
    la citation n'est jamais reprise en arabe. On coupe donc, d'après les mots horodatés, chaque
    suite de `MIXED_MIN_RUN` mots non français ou plus, et le morceau devient un candidat
    (`mixed_ar`) que `recover_arabic` retranscrit en arabe forcé. Le résultat n'est gardé que s'il
    est bien de l'arabe : un faux positif coûte un envoi, rien de plus.
    """
    out: list[dict] = []
    cut = 0
    for seg in segs:
        words = seg.get("words") or []
        text = (seg.get("text") or "").strip()
        if (
            len(words) < MIXED_MIN_RUN + 3
            or float(seg.get("end", 0.0)) - float(seg.get("start", 0.0)) < MIXED_MIN_S
            or arabic_ratio(text) > 0.3
            or abs(len(words) - len(text.split())) > 2
        ):
            out.append(seg)
            continue
        flags = [_non_french(w.get("w") or "") for w in words]
        runs, i = [], 0
        while i < len(words):
            if flags[i]:
                j = i
                while j < len(words) and flags[j]:
                    j += 1
                if j - i >= MIXED_MIN_RUN:
                    runs.append((i, j))
                i = j
            else:
                i += 1
        if not runs or any(b - a >= len(words) for a, b in runs):
            out.append(seg)
            continue
        bounds, last = [], 0
        for a, b in runs:
            if a > last:
                bounds.append((last, a, False))
            bounds.append((a, b, True))
            last = b
        if last < len(words):
            bounds.append((last, len(words), False))
        for a, b, mixed in bounds:
            part = words[a:b]
            piece = dict(seg)
            piece["words"] = part
            piece["text"] = " ".join((w.get("w") or "").strip() for w in part)
            piece["start"] = round(float(part[0]["s"]), 2)
            piece["end"] = round(float(part[-1]["e"]), 2)
            if mixed:
                piece["mixed_ar"] = True
            out.append(piece)
        cut += 1
    segs[:] = out
    return cut


# --------------------------------------------------------------------------- plages


def ranges(segs: list[dict], *, gap: float = MERGE_GAP_S, longest: float = MAX_RANGE_S) -> list[tuple]:
    """Regroupe des passages en plages d'audio : (début, fin, membres), dans l'ordre du temps.

    Une plage est un seul envoi au moteur : deux passages voisins sont transcrits ensemble, avec
    le contexte qui manquait au segment isolé (c'est ce qui remet « al-talaq, haytu yaqul » à sa
    place), et une plage trop longue est coupée pour que l'envoi reste court.
    """
    out: list[tuple[float, float, list[dict]]] = []
    for seg in sorted(segs, key=lambda s: float(s["start"])):
        start, end = float(seg["start"]), float(seg["end"])
        if out and start - out[-1][1] <= gap and max(end, out[-1][1]) - out[-1][0] <= longest:
            previous_start, previous_end, members = out[-1]
            members.append(seg)
            out[-1] = (previous_start, max(previous_end, end), members)
        else:
            out.append((start, end, [seg]))
    return out


# --------------------------------------------------------------------------- reprises


def redo_loops(
    engine: Engine, segs: list[dict], *, log=print, max_segments: int | None = None, prompt: str = ""
) -> int:
    """Retranscrit sans langue imposée les segments réduits à une boucle de répétition.

    Ces boucles recouvrent souvent de la parole française : les forcer en arabe ferait traduire le
    français en arabe. Le segment est remplacé seulement si la nouvelle version n'est plus une boucle.
    """
    done = 0
    for seg in segs:
        if max_segments is not None and done >= max_segments:
            break
        if not is_loop(seg.get("text") or ""):
            continue
        chunk = engine.chunk(float(seg["start"]), float(seg["end"]))
        if chunk is None:
            continue
        try:
            pieces = engine.transcribe(
                chunk, language=None, temperatures=(0.2, 0.4, 0.6), compression_ratio_threshold=2.0
            )
        except Exception as e:  # noqa: BLE001 — une reprise ratée ne doit pas perdre la transcription
            log(_("  retry impossible at {seconds:.1f}s: {error}", seconds=seg["start"], error=e))
            continue
        text = pieces_text(pieces)
        if not text or is_loop(text) or pieces_echo_prompt(pieces, prompt):
            continue
        seg.update(text=text, avg_logprob=round(pieces_logprob(pieces), 3), recovered="loop")
        words = pieces_words(pieces, float(seg["start"]))
        if words:
            seg["words"] = words
        done += 1
        log(_("  loop recovered at {seconds:.1f}s: {heard}", seconds=seg["start"], heard=text[:60]))
    return done


def recover_arabic(
    engine: Engine,
    segs: list[dict],
    *,
    log=print,
    max_ranges: int = RETRY_MAX,
    min_prob: float = DETECT_MIN_PROB,
    margin: float = RETRY_MARGIN,
    language: str = "",
    strict: bool = False,
    prompt: str = "",
) -> int:
    """Retranscrit en arabe forcé les passages que le moteur a rendus autrement.

    Les passages candidats sont groupés en plages (`ranges`) : un seul envoi par plage, avec le
    contexte. Un moteur qui sait détecter la langue (`detect_language`) filtre d'abord les plages
    dont il n'est pas sûr qu'elles soient arabes ; une API qui ne sait pas (Groq) s'en remet au
    seul écart de vraisemblance. Un segment n'est remplacé que si le texte obtenu est bien arabe,
    s'il n'est pas une hallucination (`invented`) et si l'arabe est plus probable que ce qui était
    écrit (`avg_logprob` supérieur de `margin`) — sauf translittération manifeste, où la langue ne
    fait aucun doute. Les bornes du segment sont conservées : le montage ne bouge pas.

    Un passage dont l'audio est muet n'est jamais envoyé : c'est là que Whisper invente des
    génériques, et les forcer en arabe ne rend que d'autres génériques. Le journal compte les
    segments examinés et les plages, dans la même unité que les remplacements.

    `strict`: the engine already writes Arabic in Arabic letters (context prompt), so only
    passages in Latin letters are retried (see `_candidate`). `prompt` is the one sent to the engine:
    a piece that recites it is refused. An engine with `arabic_probe = False` is not asked to detect
    the language here (a provider that only hears the first seconds of a French-dominated range
    would answer "fr" and cancel the retry); the likelihood margin decides.
    """
    arabic_sermon = language == "ar"
    if language != "ar":
        split_mixed(segs)
    candidates: list[dict] = []
    for seg in segs:
        if invented(seg) or not _candidate(seg, arabic_sermon=arabic_sermon, strict=strict):
            continue
        if _silent(engine, seg):
            log(_("  silence: no retry at {seconds:.1f}s", seconds=float(seg["start"])))
            continue
        candidates.append(seg)
    ranges_ = [(start, end, _spanning(segs, start, end, members)) for start, end, members in ranges(candidates)]
    replaced = examined = sent = 0
    for start, end, members in ranges_:
        if sent >= max_ranges:
            break
        chunk = engine.chunk(start, end)
        if chunk is None:
            continue
        sent += 1
        if not any(_sure(seg) for seg in members) and getattr(engine, "arabic_probe", True):
            probe = engine.detect_language(chunk)
            if probe is not None and (probe[0] != "ar" or probe[1] < min_prob):
                continue
        try:
            pieces = engine.transcribe(chunk, language="ar", temperatures=(0.0,))
        except Exception as e:  # noqa: BLE001
            log(_("  Arabic retranscription impossible at {seconds:.1f}s: {error}", seconds=start, error=e))
            continue
        examined += len(members)
        for seg, own in _split(pieces, members, start):
            text = pieces_text(own)
            if arabic_ratio(text) < 0.5 or pieces_echo_prompt(own, prompt):
                continue
            if any(invented(piece) for piece in own):
                log(
                    _(
                        "  hallucination discarded at {seconds:.1f}s: {heard}",
                        seconds=float(seg["start"]),
                        heard=text[:60],
                    )
                )
                continue
            heard = seg.get("avg_logprob")
            heard = -9.0 if heard is None else float(heard)
            if seg.get("mixed_ar"):
                if pieces_logprob(own) <= MIXED_MIN_LOGPROB:
                    continue
            elif not _sure(seg) and pieces_logprob(own) <= heard + margin:
                continue
            seg.update(text=text, avg_logprob=round(pieces_logprob(own), 3), recovered="ar")
            words = pieces_words(own, start)
            if words:
                seg["words"] = words
            replaced += 1
            log(_("  Arabic passage recovered at {seconds:.1f}s: {heard}", seconds=seg["start"], heard=text[:60]))
    if replaced:
        log(
            _(
                "Arabic passages retranscribed: {replaced} of {examined} segments, in {ranges} range(s)",
                replaced=replaced,
                examined=examined,
                ranges=sent,
            )
        )
    return replaced


def _french_share(text: str) -> float:
    """Share of common French words: a signal independent of the engine's own likelihood."""
    words = [w.strip(_FR_STRIP).lower().replace("’", "'") for w in text.split()]
    words = [w for w in words if w]
    return sum(w in _FR_COMMON for w in words) / len(words) if words else 0.0


def _french_nearby(segs: list[dict], seg: dict) -> bool:
    """French speech (Latin letters, not transliterated Arabic) within `FRENCH_CONTEXT_S` of the segment."""
    for other in segs:
        text = (other.get("text") or "").strip()
        if (
            other is seg
            or len(text.split()) < 3
            or arabic_ratio(text) > 0.3
            or translit_ratio(text) >= TRANSLIT_SUSPECT
        ):
            continue
        if abs(float(other["start"]) - float(seg["start"])) <= FRENCH_CONTEXT_S and _french_share(text) >= 0.3:
            return True
    return False


def _french_ranges(segs: list[dict], candidates: list[dict]) -> list[tuple[float, float, list[dict]]]:
    """Ranges made of candidates only: a correct segment between two of them ends the range.

    Language detection hears the first 30 s of a range and the French text replaces the whole of
    it: a neighbour that is right (a real Arabic quotation) must never be inside.
    """
    out: list[tuple[float, float, list[dict]]] = []
    for _start, _end, members in ranges(candidates, longest=FRENCH_RANGE_MAX_S):
        group: list[dict] = []
        for seg in members:
            if group:
                gap_a, gap_b = float(group[-1]["end"]), float(seg["start"])
                between = [
                    o
                    for o in segs
                    if o is not seg
                    and id(o) not in {id(g) for g in group}
                    and float(o["start"]) >= gap_a - 0.01
                    and float(o["end"]) <= gap_b + 0.01
                    and not invented(o)
                ]
                if between:
                    out.append((float(group[0]["start"]), float(group[-1]["end"]), group))
                    group = []
            group.append(seg)
        out.append((float(group[0]["start"]), max(float(g["end"]) for g in group), group))
    return out


def _covered(seg: dict, pieces: list[dict], offset: float) -> float:
    """Share of the segment's duration that the pieces' time spans cover."""
    a, b = float(seg["start"]), float(seg["end"])
    spans = sorted(
        (max(a, float(p.get("start", 0.0)) + offset), min(b, float(p.get("end", 0.0)) + offset)) for p in pieces
    )
    covered, reach = 0.0, a
    for lo, hi in spans:
        lo = max(lo, reach)
        if hi > lo:
            covered += hi - lo
            reach = hi
    return covered / (b - a) if b > a else 0.0


def recover_french(
    engine: Engine,
    segs: list[dict],
    *,
    log=print,
    max_ranges: int = FRENCH_RETRY_MAX,
    min_logprob: float = FRENCH_MIN_LOGPROB,
    prompt: str = "",
) -> int:
    """Retranscribes with French forced the passages written in Arabic letters over French speech.

    After an Arabic quotation a multilingual Whisper keeps its language and writes the French that
    follows in Arabic ("كل ما كان يفعله المسلمين هو إزالة هذه الأمور" over French speech), often with
    a good likelihood: the score alone cannot tell it from a real quotation. The engine's own
    language detection can (`detect_language`, on short ranges: it listens to the first 30 s). Only
    segments near French speech are candidates, grouped in ranges made of candidates alone, and only
    the ranges the engine hears as French are retried. The new text replaces the old one only if
    it is clearly less Arabic, without Latin-letter Arabic, likelier than `min_logprob`, made of
    common French words (a real quotation heard as French comes out as phonetic nonsense, with a
    low likelihood and few of them), not invented and not a recitation of `prompt`. An engine that
    cannot detect the language changes nothing. A candidate that received no piece is dropped as
    a duplicate only if the new text covers its time. Returns the number of segments rewritten or
    removed.
    """
    candidates = [
        seg
        for seg in segs
        if arabic_ratio((seg.get("text") or "").strip()) > 0.5
        and len((seg.get("text") or "").split()) >= 2
        and not invented(seg)
        and not _silent(engine, seg)
        and _french_nearby(segs, seg)
    ]
    replaced = sent = 0
    for start, end, members in _french_ranges(segs, candidates):
        if sent >= max_ranges:
            break
        chunk = engine.chunk(start, end)
        if chunk is None:
            continue
        sent += 1
        try:
            probe = engine.detect_language(chunk)
            if probe is None or probe[0] != "fr":
                continue
            pieces = engine.transcribe(chunk, language="fr", temperatures=(0.0,))
        except Exception as e:  # noqa: BLE001 — a failed retry must not lose the transcription
            log(_("  French retranscription impossible at {seconds:.1f}s: {error}", seconds=start, error=e))
            continue
        heard_pieces = _split(pieces, members, start)
        redone = 0
        for seg, own in heard_pieces:
            text = pieces_text(own)
            old = (seg.get("text") or "").strip()
            if (
                not text
                or arabic_ratio(text) > arabic_ratio(old) - 0.3
                or translit_ratio(text) >= TRANSLIT_SUSPECT  # a quotation turned into Latin letters
                or pieces_logprob(own) <= min_logprob
                or _french_share(text) < FRENCH_MIN_COMMON
                or pieces_echo_prompt(own, prompt)
                or any(invented(piece) for piece in own)
            ):
                continue
            seg.update(text=text, avg_logprob=round(pieces_logprob(own), 3), recovered="fr")
            words = pieces_words(own, start)
            if words:
                seg["words"] = words
            redone += 1
            log(_("  French passage recovered at {seconds:.1f}s: {heard}", seconds=seg["start"], heard=text[:60]))
        if redone:
            # The French now written may cover a neighbouring Arabic-letter candidate that received
            # no piece: the same French, "translated" a second time. It is dropped only if the new
            # text really covers its time, otherwise its words would be lost.
            given = {id(seg) for seg, _own in heard_pieces}
            good = [own_piece for seg, own in heard_pieces if seg.get("recovered") == "fr" for own_piece in own]
            doomed = {
                id(seg) for seg in members if id(seg) not in given and _covered(seg, good, start) >= FRENCH_COVERAGE
            }
            segs[:] = [seg for seg in segs if id(seg) not in doomed]
            replaced += redone + len(doomed)
    return replaced


def _spanning(segs: list[dict], start: float, end: float, members: list[dict]) -> list[dict]:
    """Complète une plage avec les segments qu'elle couvre sans qu'ils soient candidats.

    La plage d'audio est continue : le texte rendu la couvre entièrement. Un segment non candidat
    pris dedans (une phrase arabe déjà correcte entre deux passages suspects) doit donc recevoir
    aussi sa part du nouveau texte, sinon le morceau qui lui revient n'a aucun destinataire et le
    texte de la plage ne correspond plus à ce qui est écrit. Les segments inventés par le moteur
    restent dehors : ils ne sont pas de la parole.
    """
    known = {id(seg) for seg in members}
    inside = [
        seg
        for seg in segs
        if id(seg) not in known
        and float(seg["start"]) >= start - 0.01
        and float(seg["end"]) <= end + 0.01
        and not invented(seg)
    ]
    return sorted(members + inside, key=lambda seg: float(seg["start"]))


def _split(pieces: list[dict], members: list[dict], offset: float = 0.0) -> list[tuple[dict, list[dict]]]:
    """Rend à chaque segment d'origine les morceaux de la plage qui lui reviennent (plus grand recouvrement).

    Les morceaux arrivent au temps de la plage (`offset`) ; les segments, au temps de la session.
    """
    own: list[list[dict]] = [[] for _member in members]
    for piece in pieces:
        a, b = float(piece.get("start", 0.0)) + offset, float(piece.get("end", 0.0)) + offset
        best, best_overlap = None, 0.0
        for i, seg in enumerate(members):
            overlap = min(b, float(seg["end"])) - max(a, float(seg["start"]))
            if overlap > best_overlap:
                best, best_overlap = i, overlap
        if best is not None:
            own[best].append(piece)
    return [(seg, group) for seg, group in zip(members, own, strict=True) if group]


# --------------------------------------------------------------------------- morceaux du moteur


def pieces_text(pieces: list[dict]) -> str:
    return " ".join((p.get("text") or "").strip() for p in pieces if (p.get("text") or "").strip())


def pieces_logprob(pieces: list[dict]) -> float:
    """Moyenne pondérée par la durée : une longue phrase arabe pèse plus qu'un mot isolé."""
    total = sum(max(0.01, float(p.get("end", 0.0)) - float(p.get("start", 0.0))) for p in pieces)
    if not total:
        return -9.0
    return (
        sum(
            float(p.get("avg_logprob") or -9.0) * max(0.01, float(p.get("end", 0.0)) - float(p.get("start", 0.0)))
            for p in pieces
        )
        / total
    )


def pieces_words(pieces: list[dict], offset: float) -> list[dict]:
    """Mots horodatés de la plage, ramenés au temps de la session."""
    return [
        {"w": word["w"], "s": round(float(word["s"]) + offset, 2), "e": round(float(word["e"]) + offset, 2)}
        for piece in pieces
        for word in piece.get("words") or []
        if (word.get("w") or "").strip()
    ]
