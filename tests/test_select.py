"""Sélection des extraits (sada.pipeline.select) : candidats par le code, notation, sélection espacée."""

from sada.pipeline import select as S


def seg(start, end, text):
    return {"start": start, "end": end, "text": text}


def _khutba_propre(n=12):
    """Transcript artificiel : phrases françaises propres de 7 s, chacune terminée par un point."""
    return [seg(i * 8.0, i * 8.0 + 7.0, "Voici une phrase claire du discours qui se termine ici.") for i in range(n)]


def test_candidats_fenetres_propres_non_chevauchantes():
    segs = _khutba_propre(12)
    wins = S.candidate_windows(segs, 96.0, log=lambda *a: None)
    assert [w["start"] for w in wins] == [0.0, 48.0], wins
    for w in wins:
        assert 30.0 <= w["end"] - w["start"] <= 75.0, w
        assert len(w["ends"]) >= 2, w  # plusieurs fins candidates
        assert S.clean_window_text(segs, w["start"], w["end"]).rstrip().endswith(".")
    # pas de chevauchement, ordre chronologique
    for a, b in zip(wins, wins[1:], strict=False):
        assert a["end"] <= b["start"] + 1.0


def test_ancres_propres_seulement():
    """Jamais d'ancrage sur « Et »/« Donc » en pleine phrase, l'arabe ou une suite phonétique.

    Après une récitation arabe, le propos est refermé : on tolère alors une conjonction
    (« Et on ramène… »), sinon on manque des récits dont l'introduction française commence par « et »."""
    segs = [
        seg(0, 5, "Voici une introduction correcte du discours."),
        seg(5, 10, "Et cette phrase commence par une conjonction."),
        seg(10, 15, "qala anna inna qawluhu walha lahwin, un passage."),
        seg(15, 20, "أعوذ بالله من الشيطان الرجيم"),
        seg(20, 25, "Et on ramène celui qui était le plus malheureux."),
        seg(25, 30, "Seconde phrase propre qui termine le propos."),
    ]
    ancres = {segs[i]["start"] for i in S._anchor_indexes(segs)}
    assert 0.0 in ancres
    assert 25.0 in ancres
    assert 5.0 not in ancres  # « Et » en pleine phrase
    assert 10.0 not in ancres  # phonétique
    assert 15.0 not in ancres  # arabe
    assert 20.0 in ancres  # « Et » après une récitation : le propos est refermé


def test_nettoyage_phonetique_et_mot_isole():
    # suite phonétique retirée, le français qui la traduit reste
    assert S.clean_fr_text("qala anna inna qawluhu, il oublie.") == "il oublie."
    # un mot isolé (glose) reste
    assert "dunya" in S.clean_fr_text("Le mot dunya est important.")
    # espace avant ponctuation réglé
    assert S.clean_fr_text("une phrase .") == "une phrase."


def test_parsing_des_notes_robuste():
    d = {"extraits": [{"note": "7", "titre": "ok"}, {"note": 9, "titre": "autre"}, {"titre": "sans note"}]}
    assert S._parse_scores(d) == [(7.0, "ok", None), (9.0, "autre", None), None]
    assert S._parse_scores({"extraits": [{"note": 6, "titre": "t", "fin": "3"}]}) == [(6.0, "t", 3)]
    assert S._parse_scores({"extraits": "pas une liste"}) is None
    assert S._parse_scores({"autre": []}) is None
    # bornes 0..10
    assert S._parse_scores({"extraits": [{"note": 15}, {"note": -3}]}) == [(10.0, "", None), (0.0, "", None)]


def test_selection_espacee_sans_chevauchement():
    scored = [
        {"kind": "extrait", "start": 0.0, "end": 40.0, "note": 9.0, "titre": "a"},
        {"kind": "extrait", "start": 20.0, "end": 60.0, "note": 8.0, "titre": "b"},
        {"kind": "extrait", "start": 100.0, "end": 140.0, "note": 7.0, "titre": "c"},
        {"kind": "extrait", "start": 120.0, "end": 160.0, "note": 10.0, "titre": "d"},
    ]
    wins = S.pick_clips(scored, 2)
    assert [w["start"] for w in wins] == [0.0, 120.0]  # meilleures notes, espacées, chronologiques
    assert wins[1]["why"] == "d"  # le titre sert de « pourquoi »


def test_recitation_majoritaire_propose_des_clips_par_passage_et_decoupe_aux_versets():
    recited = [
        {"via": "recitation", "surah": 1, "ayah": 1, "surah_name": "Al-Faatiha", "start": 0.0, "end": 8.0},
        *[
            {
                "via": "recitation",
                "surah": 53,
                "ayah": ayah,
                "surah_name": "An-Najm",
                "start": 10.0 + (ayah - 1) * 18.0,
                "end": 26.0 + (ayah - 1) * 18.0,
            }
            for ayah in range(1, 9)
        ],
    ]
    wins = S.recitation_clips(recited, 160.0, log=lambda *_: None)
    assert wins is not None
    assert len(wins) == 2  # Fatiha is skipped; the eight-ayah passage is split at an ayah boundary
    assert wins[0]["why"] == "Sourate An-Najm, versets 1–6"
    assert wins[1]["why"] == "Sourate An-Najm, versets 7–8"
    assert all(w["kind"] == "verset" and w["end"] - w["start"] <= 120 for w in wins)


def test_recitation_clips_bridgent_une_ayah_manquante_avec_les_matches_whisper():
    matches = [
        {
            "via": "recitation",
            "surah": 1,
            "ayah": 1,
            "surah_name": "Al-Faatiha",
            "start": 0.0,
            "end": 7.0,
            "confidence": "sûr",
        },
        {
            "via": "arabe",
            "surah": 53,
            "ayah": 1,
            "surah_name": "An-Najm",
            "start": 2.0,
            "end": 8.0,
            "confidence": "court",
        },
    ]
    cursor = 10.0
    for ayah in range(2, 27):
        if ayah == 19:
            matches.append(
                {
                    "via": "arabe",
                    "surah": 53,
                    "ayah": 19,
                    "surah_name": "An-Najm",
                    "start": cursor + 1.0,
                    "end": cursor + 5.0,
                    "confidence": "court",
                }
            )
            cursor += 6.0
        if ayah in (1, 19):
            continue
        length = 40.0 if ayah == 23 else 5.5
        matches.append(
            {
                "via": "recitation",
                "surah": 53,
                "ayah": ayah,
                "surah_name": "An-Najm",
                "start": cursor,
                "end": cursor + length,
                "confidence": "sûr",
            }
        )
        cursor += length + 1.5

    wins = S.recitation_clips(matches, cursor + 10, log=lambda *_: None)
    assert wins is not None
    assert 2 <= len(wins) <= 3
    assert "versets 1–" in wins[0]["title"]
    assert wins[-1]["title"].endswith("26")
    assert all(w["method"] == "recitation" and w["end"] > w["start"] for w in wins)
    assert all(w["end"] - w["start"] <= 120 for w in wins)


def test_recitation_clips_estiment_une_ayah_manquante_sans_match_whisper():
    matches = [
        {
            "via": "recitation",
            "surah": 53,
            "ayah": ayah,
            "surah_name": "An-Najm",
            "start": (ayah - 1) * 12.0,
            "end": (ayah - 1) * 12.0 + 8.0,
            "confidence": "sûr",
        }
        for ayah in (1, 2, 4, 5)
    ]
    (candidate,) = S.recitation_clips(matches, 60.0, log=lambda *_: None)
    assert candidate["title"] == "Sourate An-Najm, versets 1–5"


def test_recitation_mode_only_replaces_speech_selection_when_it_is_most_of_session():
    matches = [{"via": "recitation", "surah": 53, "ayah": 1, "surah_name": "An-Najm", "start": 0.0, "end": 10.0}]
    assert S.recitation_clips(matches, 60.0, log=lambda *_: None) is None


def test_recitation_mode_keeps_al_fatiha_when_it_is_the_only_surah():
    matches = [
        {"via": "recitation", "surah": 1, "ayah": 1, "surah_name": "Al-Faatiha", "start": 0.0, "end": 20.0},
        {"via": "recitation", "surah": 1, "ayah": 2, "surah_name": "Al-Faatiha", "start": 21.0, "end": 40.0},
    ]
    (candidate,) = S.recitation_clips(matches, 40.0, log=lambda *_: None)
    assert candidate["why"] == "Sourate Al-Faatiha, versets 1–2"


def test_repli_sans_modele(monkeypatch):
    segs = _khutba_propre(20)
    # sans LLM : note heuristique seule
    scored = S.score_candidates(
        S.candidate_windows(segs, 160.0, log=lambda *a: None), segs, use_llm=False, log=lambda *a: None
    )
    assert scored and all(w["method"] == "heuristique" and w["note"] > 0 for w in scored)

    logs = []
    wins = S.select_clips(segs, 160.0, 3, use_llm=False, log=logs.append)
    assert 1 <= len(wins) <= 3
    assert all(w["method"] == "heuristique" for w in wins)
    assert any("candidates" in ligne for ligne in logs) and any("kept" in ligne for ligne in logs)

    # modèle indisponible : chaque lot retombe sur l'heuristique, rien ne lève
    monkeypatch.setattr(S.llm, "ask_json", lambda prompt, timeout, log: None)
    scored2 = S.score_candidates(
        S.candidate_windows(segs, 160.0, log=lambda *a: None), segs, use_llm=True, log=lambda *a: None
    )
    assert scored2 and all(w["method"] == "heuristique" for w in scored2)


# --- fin du point : plusieurs fins, suite montrée au modèle, transitions, citations arabes ---


def _clip65():
    """Reproduit le clip 65 : le point de l'imam court sur 32 s puis s'achève ; l'ancienne règle fermait
    à la première fin de phrase après 30 s, au milieu du développement."""
    return [
        seg(0, 12, "Le Prophète nous apprend que la patience est une lumière."),
        seg(12, 22, "Elle éclaire le croyant dans l'épreuve."),
        seg(22, 32, "Quand tout s'effondre, elle le tient debout."),
        seg(32, 42, "C'est pourquoi celui qui patiente ne perd jamais."),
        seg(42, 50, "Voilà le point : la patience est une récompense."),
        seg(50, 60, "Le deuxième point est la gratitude."),
        seg(60, 70, "La gratitude ouvre les portes de la baraka."),
    ]


def test_clip65_la_fin_n_est_plus_coupee_a_32_s():
    segs = _clip65()
    (c, *_) = S.candidate_windows(segs, 70.0, log=lambda *a: None)
    assert c["start"] == 0.0
    assert c["end"] == 50.3  # sans modèle non plus : plus de coupe à 32 s, en plein développement
    ends = [e["end"] for e in c["ends"]]
    assert 32.3 in ends and 50.3 in ends  # plusieurs fins candidates
    assert c["ends"][ends.index(60.3)]["transition"] is True  # « Le deuxième point est… »
    # le modèle voit la suite et choisit la fin du point (50,3 s), pas la première phrase après 30 s
    text = S.prompt_text(c, segs)
    assert "[FIN 4]" in text and "[FIN 5 — annonce" in text
    assert "La gratitude ouvre" in text  # texte qui suit la dernière fin possible


def test_le_modele_choisit_la_fin_du_point(monkeypatch):
    segs = _clip65()
    (c, *_) = S.candidate_windows(segs, 70.0, log=lambda *a: None)
    ends = [e["end"] for e in c["ends"]]
    vus = []

    def faux(prompt, timeout, log):
        vus.append(prompt)
        return {"extraits": [{"note": 8, "titre": "La patience", "fin": ends.index(50.3) + 1}]}

    monkeypatch.setattr(S.llm, "ask_json", faux)
    (r,) = S.score_candidates([c], segs, use_llm=True, log=lambda *a: None)
    assert r["end"] == 50.3 and r["note"] == 8.0
    assert "[FIN" in vus[0] and "fin" in vus[0]


def test_fin_sur_transition_remplacee_ou_penalisee():
    segs = _clip65()
    (c, *_) = S.candidate_windows(segs, 70.0, log=lambda *a: None)
    ends = [e["end"] for e in c["ends"]]
    c["note"] = 8.0
    S.apply_end(c, ends.index(60.3) + 1)  # fin sur l'annonce : repli sur la fin propre la plus proche
    assert c["end"] != 60.3 and c["note"] == 8.0
    toutes = {"start": 0.0, "end": 40.0, "note": 8.0, "ends": [{"end": 40.0, "transition": True}]}
    S.apply_end(toutes, 1)
    assert toutes["note"] == 8.0 - S.TRANSITION_PENALTY
    S.apply_end(toutes, 99)  # numéro invalide : la fin par défaut reste
    assert toutes["end"] == 40.0


def test_fin_par_defaut_sans_modele_evite_la_transition():
    segs = [
        seg(0, 20, "Voici une idée claire qui se développe longuement."),
        seg(20, 32, "Le deuxième point est la gratitude."),
        seg(32, 45, "La gratitude change tout pour celui qui la vit."),
    ]
    (c, *_) = S.candidate_windows(segs, 45.0, log=lambda *a: None)
    assert c["end"] == 45.0  # pas sur l'annonce à 32,3 s


def test_une_citation_arabe_ne_ferme_plus_la_fenetre():
    segs = [
        seg(0, 14, "Allah dit dans son livre, et voici ce qu'il nous enseigne:"),
        seg(14, 24, "Il nous rappelle l'essentiel de ce verset."),
        seg(24, 34, "Écoutez bien cette parole."),
        seg(34, 42, "إِنَّ مَعَ الْعُسْرِ يُسْرًا"),
        seg(42, 56, "Avec la difficulté vient la facilité, c'est la promesse d'Allah."),
    ]
    (c, *_) = S.candidate_windows(segs, 56.0, log=lambda *a: None)
    # avant : fermeture à 34,3 s juste avant l'arabe ; maintenant la fin est après la traduction
    assert c["end"] == 56.0
    avant = next(e for e in c["ends"] if e["end"] == 34.3)
    assert avant["before_arabic"] is True  # fin possible mais signalée, jamais retenue par défaut
    text = S.prompt_text(c, segs)
    assert S.ARABIC_MARK in text and "Avec la difficulté" in text
