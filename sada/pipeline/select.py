"""Sélection des extraits (clips verticaux) : le code génère les candidats, un petit modèle les note,
le code retient les N meilleurs.

Conception (décision 11/2026, remplace « un appel modèle pour tout le transcript qui rend des bornes ») :

1. Candidats générés par le code : fenêtres glissant sur toute la séance, ouvertes sur un début de
   phrase propre (jamais « et / donc / parce que / mais », jamais en pleine phrase). Chaque candidat
   porte PLUSIEURS fins possibles (toute ponctuation forte entre 15 et 120 s), dont celles qui
   annoncent seulement le point suivant sont repérées comme transitions. Une citation arabe ne
   ferme plus la fenêtre : le propos continue après elle. Filtres : français
   lisible (l'arabe phonétique est pénalisé via drop_translit_runs, les boucles via is_loop, les
   segments vides ou trop courts écartés). Dédoublonnage des chevauchements. Visée : 20 à 40 candidats.
2. Notation par le modèle : UN petit prompt par lot de 5 candidats au maximum, texte nettoyé du
   candidat (lignes arabes remplacées par un repère, suites phonétiques retirées) suivi du texte qui
   vient APRÈS lui ; le modèle choisit aussi la fin du point parmi les fins repérées, grille simple (autonome, idée forte
   ou récit avec une chute, émotion ou utilité, propreté), réponse JSON minuscule. Sortie malformée :
   repli sur la note heuristique.
3. Sélection finale par le code : les N meilleures notes, espacement minimal sur la durée, sans
   chevauchement.
4. Sans modèle (ou modèle indisponible) : la note heuristique seule décide.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

from wordfreq import zipf_frequency

from ..i18n import _
from ..text import duration as fmt_t
from ..text import is_arabic, is_translit_word
from . import clips as clipmod
from . import llm
from .repair import is_loop

CAND_MIN, CAND_MAX = 30.0, 75.0  # durée visée pour la fin par défaut (sans modèle)
END_MIN, END_MAX = 15.0, 120.0  # bornes des fins candidates d'un extrait
TRANSITION_PENALTY = 3.0  # retrait de note si toutes les fins possibles sont des annonces
TARGET = 50.0  # durée cible d'un extrait
MAX_ENDS = 12  # fins proposées au modèle par candidat
FOLLOW_WORDS = 60  # mots de la suite montrés au modèle après la dernière fin possible
MAX_CANDIDATES = 40
BATCH = 5
MIN_SEP = 45.0  # espacement minimal entre deux extraits retenus (secondes)
SCORE_TIMEOUT = 240
RECITATION_DOMINANT_SHARE = 0.5
RECITATION_PASSAGE_GAP_S = 20.0
RECITATION_CLIP_MIN_S, RECITATION_CLIP_MAX_S = 30.0, 120.0
RECITATION_CLIP_TAIL_S = 1.0
END_PUNCT = (".", "!", "?", "؟", "»", "…")

# Mots qui ne doivent pas ouvrir un extrait : le clip doit se comprendre sans ce qui précède.
# Seules les conjonctions/connecteurs comptent : un pronom (« On le plonge. ») ou un article
# (« La patience… ») peut ouvrir une phrase autonome. Les continuations en minuscules sont déjà
# écartées par la règle de la majuscule dans _anchor_indexes.
CONNECTORS = frozenset(
    "et donc parce mais puis car or alors ensuite enfin bref voilà puisque lorsque quand comme sinon "
    "soit sauf cependant pourtant néanmoins aussi ou".split()
)

# Phrase qui annonce seulement le point suivant : un extrait ne doit pas finir dessus.
TRANSITION = re.compile(
    r"\b(?:premi[èe]re?|deuxi[èe]me|second[e]?|troisi[èe]me|quatri[èe]me|cinqui[èe]me|dernier|derni[èe]re|"
    r"prochain[e]?|suivant[e]?|autre)\s+(?:point|chose|conseil|rappel|raison|[ée]l[ée]ment|principe|partie|"
    r"leçon|le[çc]on|aspect|th[èe]me|sujet)\b"
    r"|\b(?:passons|venons|abordons|arrivons|j'en viens|nous en venons|en viens)\b"
    r"|\b(?:premi[èe]rement|deuxi[èe]mement|troisi[èe]mement|en second lieu|en deuxi[èe]me lieu|"
    r"pour commencer|pour finir|ensuite)\b",
    re.IGNORECASE,
)

_WORD = re.compile(r"[a-zàâçéèêëîïôûùüœ'’-]+")


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"\S+", text or "")]


def _ends_strong(text: str) -> bool:
    t = (text or "").strip()
    return bool(t) and t[-1] in END_PUNCT


def _is_foreign(word: str) -> bool:
    """Mot ni français ni glose : phonétique arabe ou hors lexique (même règle que les sous-titres)."""
    bare = word.strip('.,;:!?«»"()')
    if not bare:
        return False
    return is_translit_word(bare) or zipf_frequency(bare, "fr") < 2.3


def _starts_with_connector(text: str) -> bool:
    m = _WORD.search((text or "").lower())
    return bool(m) and m.group(0) in CONNECTORS


def clean_fr_text(text: str) -> str:
    """Français nettoyé : les suites d'arabe phonétique (>= 2 mots) sont retirées, les espaces réglés.

    Même règle que les sous-titres (clips.drop_translit_runs) : les mots isolés (« dunya », « fitna »)
    restent, une citation arabe recopiée en lettres latines disparaît (l'orateur la traduit juste après).
    """
    kept = clipmod.drop_translit_runs([{"w": w} for w in _words(text)], run=2)
    txt = " ".join(x["w"] for x in kept)
    txt = re.sub(r"\s+", " ", txt).strip()
    return re.sub(r"\s+([,.;:!?…])", r"\1", txt)


def lighten_segments(segments: list[dict]) -> list[str]:
    """Transcription allégée pour le résumé : lignes arabes retirées, phonétique retirée, horodatées."""
    out = []
    for s in segments:
        t = (s.get("text") or "").strip()
        if not t or is_arabic(t):
            continue
        t = clean_fr_text(t)
        if t:
            out.append(f"[{fmt_t(s['start'])}] {t}")
    return out


def _readable(text: str) -> bool:
    """Segment majoritairement du français lisible (ni boucle, ni suite phonétique dominante)."""
    if is_loop(text):
        return False
    ws = _words(text)
    if not ws:
        return False
    foreign = sum(1 for w in ws if _is_foreign(w))
    return foreign / len(ws) < 0.5


def _anchor_indexes(segments: list[dict]) -> list[int]:
    """Index des segments qui peuvent ouvrir un extrait : début de phrase propre, français lisible.

    Whisper met une majuscule en début de phrase (et coupe parfois le mot précédent en plein milieu) :
    un segment qui ouvre sur une majuscule est un début de phrase exploitable, même si le segment
    précédent ne se termine pas par une ponctuation. Un segment en minuscule (« ponger », « apri »)
    continue le mot ou la phrase précédente : on l'écarte. Après une récitation arabe, on tolère même
    une conjonction (« Et on ramène… ») : la récitation a refermé le propos.
    """
    idxs = []
    for i, s in enumerate(segments):
        t = (s.get("text") or "").strip()
        if not t or is_arabic(t) or len(t) < 12:
            continue
        if not _readable(t):
            continue
        prev = segments[i - 1] if i > 0 else None
        prev_ar = prev is not None and is_arabic((prev.get("text") or "").strip())
        c = t[0]
        if not (i == 0 or prev_ar or (c.isupper() and c.isascii() and c.isalpha())):
            continue
        if _starts_with_connector(t) and not prev_ar:
            continue
        idxs.append(i)
    return idxs


def is_transition(text: str) -> bool:
    """La phrase annonce le point suivant (« le deuxième point est… », « passons à… ») au lieu de le traiter."""
    sents = re.split(r"(?<=[.!?…»])\s+", (text or "").strip())
    last = sents[-1] if sents else ""
    return bool(TRANSITION.search(last))


def _is_ar(seg: dict) -> bool:
    return is_arabic((seg.get("text") or "").strip())


def _end_options(segments: list[dict], i: int, speech_end: float) -> list[dict]:
    """Fins possibles d'un extrait ouvert sur le segment i : chaque segment français terminé par une
    ponctuation forte entre END_MIN et END_MAX secondes. Une citation arabe ne ferme PAS la fenêtre
    (le propos se poursuit après elle) ; une fin juste avant une citation est signalée, pas retenue seule."""
    a = segments[i]["start"]
    out = []
    for j in range(i, len(segments)):
        s = segments[j]
        if s["start"] > speech_end:
            break
        t = (s.get("text") or "").strip()
        if _is_ar(s):
            continue
        dur = s["end"] - a
        if dur > END_MAX:
            break
        if dur < END_MIN or not _ends_strong(t):
            continue
        nxt = segments[j + 1] if j + 1 < len(segments) else None
        out.append(
            {
                "end": round(min(s["end"] + 0.3, speech_end), 2),
                "transition": is_transition(t),
                "before_arabic": nxt is not None and _is_ar(nxt),
            }
        )
    return out


def _default_end(ends: list[dict], a: float) -> dict | None:
    """Fin sans modèle : parmi les fins propres (ni transition, ni juste avant une citation) d'au moins
    CAND_MIN s, celle dont la durée est la plus proche de la cible (50 s) ; à défaut la plus longue fin
    propre, puis la moins mauvaise. On ne s'arrête plus à la première fin de phrase après 30 s."""
    if not ends:
        return None
    clean = [e for e in ends if not e["transition"] and not e["before_arabic"]]
    pool = clean or [e for e in ends if not e["transition"]] or ends
    long_enough = [e for e in pool if e["end"] - a >= CAND_MIN]
    if long_enough:
        return min(long_enough, key=lambda e: abs(e["end"] - a - TARGET))
    return pool[-1]


def _window_from(segments: list[dict], i: int, speech_end: float) -> dict | None:
    """Candidat ouvert sur le segment i avec toutes ses fins possibles, ou None s'il n'en a aucune."""
    a = segments[i]["start"]
    ends = _end_options(segments, i, speech_end)
    if not ends:
        return None
    ends = ends[:MAX_ENDS]
    d = _default_end(ends, a)
    return {"start": a, "end": d["end"], "ends": ends}


def _french_words(segments: list[dict], a: float, b: float) -> list[str]:
    out = []
    for s in segments:
        if s["end"] <= a or s["start"] >= b:
            continue
        t = (s.get("text") or "").strip()
        if is_arabic(t):
            continue
        out.extend(_words(t))
    return out


def clean_window_text(segments: list[dict], a: float, b: float) -> str:
    """Texte du candidat seul, nettoyé (lignes arabes et suites phonétiques retirées)."""
    kept = clipmod.drop_translit_runs([{"w": w} for w in _french_words(segments, a, b)], run=2)
    txt = " ".join(x["w"] for x in kept)
    txt = re.sub(r"\s+", " ", txt).strip()
    return re.sub(r"\s+([,.;:!?…])", r"\1", txt)


def heuristic_note(cand: dict, segments: list[dict]) -> float:
    """Note 0-10 sans modèle : lisibilité du français APRÈS nettoyage (c'est ce que le modèle voit),
    durée dans la cible, pas de récitation qui noie l'extrait, prime à une question posée en ouverture.
    La suite phonétique est retirée par le nettoyage : elle ne doit donc pas faire baisser la note,
    seuls les mots étrangers isolés (que le nettoyage laisse passer) comptent en défaveur."""
    a, b = cand["start"], cand["end"]
    txt = clean_window_text(segments, a, b)
    cw = _words(txt)
    if not cw:
        return 0.0
    foreign = sum(1 for w in cw if _is_foreign(w))
    readability = 1.0 - foreign / len(cw)
    arabic_t, loops, nseg = 0.0, 0, 0
    for s in segments:
        if s["end"] <= a or s["start"] >= b:
            continue
        t = (s.get("text") or "").strip()
        ov = max(0.0, min(s["end"], b) - max(s["start"], a))
        nseg += 1
        if is_arabic(t):
            arabic_t += ov
        elif is_loop(t):
            loops += 1
    arabic_share = arabic_t / (b - a) if b > a else 1.0
    loop_share = loops / nseg if nseg else 0.0
    dur = b - a
    length_ok = max(0.0, 1.0 - abs(dur - 50.0) / 50.0)
    hook = 1.0 if any("?" in w for w in cw[:12]) else 0.0
    note = 10.0 * (
        0.45 * readability + 0.20 * length_ok + 0.15 * (1.0 - arabic_share) + 0.05 * (1.0 - loop_share) + 0.15 * hook
    )
    return round(min(10.0, max(0.0, note)), 2)


def candidate_windows(segments: list[dict], duration: float, log=print) -> list[dict]:
    """Fenêtres candidates (fins de 15 à 120 s, fin par défaut ≥ 30 s), dédoublonnées, 20 à 40, note heuristique."""
    if not segments:
        return []
    speech_end = min(duration, segments[-1]["end"] + 0.8)
    anchors = _anchor_indexes(segments)
    wins: list[dict] = []
    for i in anchors:
        w = _window_from(segments, i, speech_end)
        if w:
            wins.append(
                {
                    "kind": "extrait",
                    "start": round(w["start"], 2),
                    "end": round(w["end"], 2),
                    "ends": w["ends"],
                    "note": 0.0,
                    "titre": "",
                    "method": "",
                }
            )
    # Dédoublonner les chevauchements : glissement chronologique, la première fenêtre d'une zone
    # garde le début du propos (le « pourquoi » d'introduction) plutôt qu'un morceau déjà engagé.
    wins.sort(key=lambda w: w["start"])
    dedup: list[dict] = []
    for w in wins:
        if dedup and w["start"] < dedup[-1]["end"] - 1.0:
            continue
        dedup.append(w)
    for w in dedup:
        w["note"] = heuristic_note(w, segments)
    if len(dedup) > MAX_CANDIDATES:
        dedup = sorted(dedup, key=lambda w: -w["note"])[:MAX_CANDIDATES]
        dedup.sort(key=lambda w: w["start"])
    log(
        _(
            "clips: {generated} windows generated, {kept} candidates after deduplication",
            generated=len(wins),
            kept=len(dedup),
        )
    )
    return dedup


ARABIC_MARK = "[citation en arabe]"


def prompt_text(cand: dict, segments: list[dict]) -> str:
    """Texte vu par le modèle : le français du candidat jusqu'à sa dernière fin possible, repères
    « [FIN n] » après chaque fin candidate (« annonce » pour une transition), puis la SUITE hors extrait."""
    ends = cand.get("ends") or [{"end": cand["end"], "transition": False}]
    a, last = cand["start"], max(e["end"] for e in ends)
    marks = {}
    for n, e in enumerate(ends, 1):
        marks[e["end"]] = f"[FIN {n}{' — annonce du point suivant' if e.get('transition') else ''}]"
    parts: list[str] = []
    after: list[str] = []
    pending = sorted(marks)
    for s in segments:
        if s["end"] <= a:
            continue
        if s["start"] >= last:
            if len(after) < FOLLOW_WORDS:
                t = ARABIC_MARK if _is_ar(s) else clean_fr_text(s.get("text") or "")
                if t:
                    after.extend(t.split() if t != ARABIC_MARK else [t])
            else:
                break
            continue
        t = ARABIC_MARK if _is_ar(s) else clean_fr_text(s.get("text") or "")
        if t and not (parts and parts[-1] == ARABIC_MARK and t == ARABIC_MARK):
            parts.append(t)
        while pending and s["end"] + 0.3 >= pending[0] - 0.01:
            parts.append(marks[pending.pop(0)])
    text = " ".join(parts)
    follow = " ".join(after[:FOLLOW_WORDS])
    return text + (f"\nSUITE (hors extrait) : {follow}" if follow else "")


def _score_prompt(texts: list[str]) -> str:
    blocks = "\n\n".join(f"EXTRAIT {k} :\n{t}" for k, t in enumerate(texts, 1))
    return (
        "Tu évalues des extraits candidats d'une khutba (transcription automatique, donc erreurs possibles).\n"
        "Pour CHAQUE extrait, juge sur cette grille :\n"
        " - autonome : compréhensible sans ce qui précède ;\n"
        " - idée forte, ou récit qui va au bout avec une chute ;\n"
        " - émotion ou utilité pratique pour l'auditeur ;\n"
        " - propreté : pas de charabia, pas de suite de mots sans sens.\n"
        "Le texte de chaque extrait porte des repères [FIN n] : ce sont les fins possibles. Choisis la fin où le point\n"
        "de l'imam est abouti (idée terminée, conclusion ou chute donnée), jamais au milieu d'un développement, jamais\n"
        "sur une phrase qui annonce seulement le point suivant, et jamais juste avant une citation arabe qui le\n"
        "complète. Le passage SUITE montre ce qui vient après : aide-toi-en pour savoir si le point continue.\n"
        "Note l'extrait tel qu'il s'arrête à la fin choisie.\n"
        "Note de 0 à 10 en étalant tes notes (la moyenne de la fournée doit être autour de 5) :\n"
        "  8-10 : récit mémorable ou idée forte avec une chute, émotion, utile ;\n"
        "  5-7 : correct et propre mais sans relief ;\n"
        "  <5 : confus, générique, répétitif ou charabia.\n"
        "Donne aussi un titre court (5 mots au plus) pour chaque extrait.\n"
        'Réponds UNIQUEMENT un objet JSON : {"extraits": [{"note": 7, "titre": "...", "fin": 2}, ...]}, '
        "un objet par extrait, dans le même ordre.\n\n" + blocks
    )


def _parse_scores(d: dict) -> list[tuple[float, str, int | None] | None] | None:
    """(note, titre, numéro de la fin choisie ou None) par extrait ; None si la note manque."""
    items = d.get("extraits") if isinstance(d, dict) else None
    if not isinstance(items, list):
        return None
    out: list[tuple[float, str, int | None] | None] = []
    for e in items:
        if not isinstance(e, dict):
            out.append(None)
            continue
        raw = e.get("note")
        if raw is None:
            out.append(None)
            continue
        try:
            note = float(raw)
        except (TypeError, ValueError):
            out.append(None)
            continue
        try:
            fin = int(e.get("fin"))
        except (TypeError, ValueError):
            fin = None
        out.append((max(0.0, min(10.0, note)), str(e.get("titre") or "").strip()[:80], fin))
    return out


def apply_end(cand: dict, fin: int | None) -> None:
    """Fixe la fin du candidat sur la fin choisie par le modèle. Une fin invalide garde la fin par défaut ;
    une fin sur transition est remplacée par la fin propre la plus proche, sinon la note est pénalisée."""
    ends = cand.get("ends") or []
    if not (isinstance(fin, int) and 1 <= fin <= len(ends)):
        return
    e = ends[fin - 1]
    if e.get("transition"):
        clean = [x for x in ends if not x.get("transition")]
        if clean:
            e = min(clean, key=lambda x: abs(x["end"] - e["end"]))
        else:
            cand["note"] = max(0.0, cand["note"] - TRANSITION_PENALTY)
    cand["end"] = e["end"]


def _score_batch(texts: list[str], log) -> list[tuple[float, str, int | None] | None] | None:
    d = llm.ask_json(_score_prompt(texts), SCORE_TIMEOUT, log)
    return _parse_scores(d) if d else None


def score_candidates(cands: list[dict], segments: list[dict], use_llm: bool = True, log=print) -> list[dict]:
    """Note chaque candidat (modèle par lots de 5, sinon heuristique). Repli heuristique par candidat."""
    if not cands:
        return cands
    if not use_llm:
        for c in cands:
            c["note"] = heuristic_note(c, segments)
            c["titre"] = ""
            c["method"] = "heuristique"
        return cands
    batches = [cands[i : i + BATCH] for i in range(0, len(cands), BATCH)]
    texts = [[prompt_text(c, segments) for c in b] for b in batches]

    def run(batch_texts):
        try:
            return _score_batch(batch_texts, log)
        except Exception as e:  # noqa: BLE001 — un modèle lent/indisponible ne bloque pas le pipeline
            log(_("clips: batch not scored ({error})", error=e))
            return None

    results = []
    if len(batches) > 1:
        with ThreadPoolExecutor(max_workers=3) as ex:
            results = list(ex.map(run, texts))
    else:
        results = [run(t) for t in texts]

    scored = 0
    for batch_cands, batch_texts, res in zip(batches, texts, results, strict=False):
        parsed = res if isinstance(res, list) else [None] * len(batch_cands)
        for c, _t, pr in zip(batch_cands, batch_texts, parsed, strict=False):
            if pr is not None:
                c["note"], c["titre"] = pr[0], pr[1]
                apply_end(c, pr[2])
                c["method"] = llm.settings().label()
                scored += 1
            else:
                c["note"] = heuristic_note(c, segments)
                c["titre"] = ""
                c["method"] = "heuristique"
    log(
        _(
            "clips: {scored}/{total} candidates scored by the model, the rest stays heuristic",
            scored=scored,
            total=len(cands),
        )
    )
    return cands


def pick_clips(scored: list[dict], n: int, min_sep: float = MIN_SEP) -> list[dict]:
    """Les N meilleures notes, espacement minimal, sans chevauchement ; ordre chronologique."""
    chosen: list[dict] = []
    for c in sorted(scored, key=lambda c: -c["note"]):
        if len(chosen) >= n:
            break
        if any(c["start"] < o["end"] - 1.0 and c["end"] > o["start"] + 1.0 for o in chosen):
            continue
        if any(abs(c["start"] - o["start"]) < min_sep for o in chosen):
            continue
        chosen.append(c)
    chosen.sort(key=lambda c: c["start"])
    for c in chosen:
        c.pop("ends", None)
        c["why"] = c.get("titre") or f"extrait noté {c['note']:.0f}/10"
    return chosen


def select_clips(segments: list[dict], duration: float, n: int, use_llm: bool = True, log=print) -> list[dict]:
    """Chaîne complète : candidats -> notation -> sélection. Rend les fenêtres prêtes à monter."""
    cands = candidate_windows(segments, duration, log=log)
    if not cands:
        log(_("clips: no publishable candidate"))
        return []
    scored = score_candidates(cands, segments, use_llm=use_llm, log=log)
    wins = pick_clips(scored, n)
    for w in wins:
        log(
            _(
                "clips: kept {start}→{end} score {note:.1f} “{why}”",
                start=fmt_t(w["start"]),
                end=fmt_t(w["end"]),
                note=w["note"],
                why=w["why"],
            )
        )
    return wins


def _recitation_share(matches: list[dict], duration: float) -> float:
    """Share of the session covered by the union of recitation runs."""
    if duration <= 0:
        return 0.0
    spans = sorted(
        (max(0.0, float(m["start"])), min(duration, float(m["end"])))
        for m in matches
        if m.get("via") == "recitation" and float(m["end"]) > float(m["start"])
    )
    covered = 0.0
    if spans:
        start, end = spans[0]
        for left, right in spans[1:]:
            if left <= end:
                end = max(end, right)
            else:
                covered += end - start
                start, end = left, right
        covered += end - start
    return covered / duration


def _passage_pieces(passage: list[dict]) -> list[list[dict]]:
    """Split a surah passage at ayah boundaries, aiming for 30–120-second pieces."""
    pieces: list[list[dict]] = []
    current: list[dict] = []
    for match in passage:
        if current:
            span_with_next = float(match["end"]) - float(current[0]["start"]) + RECITATION_CLIP_TAIL_S
            span = float(current[-1]["end"]) - float(current[0]["start"]) + RECITATION_CLIP_TAIL_S
            if span >= RECITATION_CLIP_MIN_S and span_with_next > RECITATION_CLIP_MAX_S:
                pieces.append(current)
                current = []
        current.append(match)
        span = float(current[-1]["end"]) - float(current[0]["start"]) + RECITATION_CLIP_TAIL_S
        if span >= RECITATION_CLIP_MAX_S and len(current) > 1:
            pieces.append(current)
            current = []
    if current:
        pieces.append(current)

    # Keep a short tail with the previous piece where possible instead of proposing a tiny clip.
    if len(pieces) > 1:
        tail = pieces[-1]
        prior = pieces[-2]
        combined = float(tail[-1]["end"]) - float(prior[0]["start"])
        if (
            float(tail[-1]["end"]) - float(tail[0]["start"]) + RECITATION_CLIP_TAIL_S < RECITATION_CLIP_MIN_S
            and combined + RECITATION_CLIP_TAIL_S <= RECITATION_CLIP_MAX_S
        ):
            pieces[-2:] = [prior + tail]
    return pieces


def recitation_clips(matches: list[dict], duration: float, log=print) -> list[dict] | None:
    """Recitation-mode candidates, or None when normal French-speech selection should be used.

    Consecutive ayahs in one surah form a passage (up to 20 seconds of silence between ayahs).
    When other surahs are present, Al-Fatiha is omitted as the opening prayer.
    """
    recited = sorted(
        (m for m in matches if m.get("via") == "recitation"),
        key=lambda m: (float(m["start"]), float(m["end"])),
    )
    share = _recitation_share(recited, duration)
    if share < RECITATION_DOMINANT_SHARE:
        return None

    whisper = [
        m
        for m in matches
        if m.get("via") != "recitation"
        and m.get("confidence") in ("sûr", "court", "ia")
        and m.get("surah") is not None
        and m.get("ayah") is not None
    ]

    def whisper_ayah(surah: int, ayah: int, start: float, end: float) -> dict | None:
        candidates = [
            m
            for m in whisper
            if int(m["surah"]) == surah
            and int(m["ayah"]) == ayah
            and float(m["start"]) <= end
            and float(m["end"]) >= start
        ]
        return min(candidates, key=lambda m: abs(float(m["start"]) - start), default=None)

    def open_passage(match: dict) -> list[dict]:
        prefix = whisper_ayah(
            int(match["surah"]),
            int(match["ayah"]) - 1,
            float(match["start"]) - RECITATION_PASSAGE_GAP_S,
            float(match["start"]),
        )
        if prefix and float(match["start"]) - float(prefix["end"]) <= RECITATION_PASSAGE_GAP_S:
            return [prefix, match]
        return [match]

    passages: list[list[dict]] = []
    for match in recited:
        if not passages:
            passages.append(open_passage(match))
            continue
        previous = passages[-1][-1]
        adjacent = (
            int(match["surah"]) == int(previous["surah"])
            and int(match["ayah"]) == int(previous["ayah"]) + 1
            and float(match["start"]) - float(previous["end"]) <= RECITATION_PASSAGE_GAP_S
        )
        if adjacent:
            passages[-1].append(match)
            continue

        one_missing = (
            int(match["surah"]) == int(previous["surah"])
            and int(match["ayah"]) == int(previous["ayah"]) + 2
            and float(match["start"]) - float(previous["end"]) <= RECITATION_PASSAGE_GAP_S
        )
        if one_missing:
            missing_ayah = int(previous["ayah"]) + 1
            bridge = whisper_ayah(
                int(previous["surah"]),
                missing_ayah,
                float(previous["end"]) - 1.0,
                float(match["start"]) + 1.0,
            )
            if bridge is None:
                left, right = float(previous["end"]), float(match["start"])
                bridge = {
                    **previous,
                    "ayah": missing_ayah,
                    "ref": f"{previous['surah']}:{missing_ayah}",
                    "start": min(left, right),
                    "end": max(left, right),
                    "via": "bridge",
                }
            passages[-1].extend((bridge, match))
        else:
            passages.append(open_passage(match))

    has_other_surah = any(int(passage[0]["surah"]) != 1 for passage in passages)
    candidates: list[dict] = []
    for passage in passages:
        if has_other_surah and int(passage[0]["surah"]) == 1:
            continue
        name = str(passage[0].get("surah_name") or f"#{passage[0]['surah']}")
        for piece in _passage_pieces(passage):
            clip_starts = [float(m["clip_start"]) for m in piece if m.get("clip_start")]
            start = min([float(piece[0]["start"]), *clip_starts])
            end = min(duration, float(piece[-1]["end"]) + RECITATION_CLIP_TAIL_S)
            if end - start < 5.0 or end - start > 180.0:
                continue
            first, last = int(piece[0]["ayah"]), int(piece[-1]["ayah"])
            ayah_label = f"versets {first}–{last}" if first != last else f"verset {first}"
            title = f"Sourate {name}, {ayah_label}"
            candidates.append(
                {
                    "kind": "verset",
                    "start": round(start, 2),
                    "end": round(end, 2),
                    "note": 10.0,
                    "titre": title,
                    "title": title,
                    "method": "recitation",
                    "why": title,
                }
            )

    log(
        _(
            "clips: recitation mode, {share:.0f}% of the session; {count} surah passage candidate(s)",
            share=share * 100,
            count=len(candidates),
        )
    )
    return candidates
