from sada.pipeline.arabic import normalize
from sada.pipeline.verses import VerseIndex, detect

VERSES = [
    {"surah": 112, "ayah": 1, "surah_name": "Al-Ikhlas", "text": "قل هو الله أحد", "fr": "Dis : Il est Allah, Unique."},
    {"surah": 103, "ayah": 1, "surah_name": "Al-Asr", "text": "والعصر", "fr": ""},
    {
        "surah": 2,
        "ayah": 153,
        "surah_name": "Al-Baqara",
        "text": "يا أيها الذين آمنوا استعينوا بالصبر والصلاة إن الله مع الصابرين",
        "fr": "Ô vous qui croyez !",
    },
    {"surah": 65, "ayah": 2, "surah_name": "At-Talaq", "text": "ومن يتق الله يجعل له مخرجا", "fr": ""},
]
for v in VERSES:
    v["norm"] = normalize(v["text"])


def test_normalize():
    assert normalize("بِسْمِ ٱللَّهِ الرَّحْمَٰنِ") == "بسم الله الرحمن"
    assert normalize("إِنَّ أُمَّةً مُؤْمِنَةً") == "ان امه مومنه"
    assert normalize("Bonjour الله 123") == "الله"


def seg(t0, t1, text):
    return {"start": t0, "end": t1, "text": text}


def test_detects_with_whisper_style_errors_and_diacritics():
    idx = VerseIndex(VERSES)
    segs = [
        seg(0, 5, "Mes frères et sœurs, rappelez-vous"),
        seg(5, 12, "يَا أَيُّهَا الَّذِينَ آمَنُوا اسْتَعِينُوا بِالصَّبْرِ وَالصَّلَاةِ إِنَّ اللَّهَ مَعَ الصَّابِرِينَ"),
        seg(60, 64, "يا ايها الذين امنو استعينو بالصبر و الصلاه ان الله مع الصابرين"),  # no diacritics, typos
        seg(100, 104, "وَمَنْ يَتَّقِ اللَّهَ يَجْعَلْ لَهُ مَخْرَجًا"),
    ]
    ms = detect(segs, idx)
    refs = [(m.ref, round(m.start)) for m in ms]
    assert ("2:153", 5) in refs and ("2:153", 60) in refs and ("65:2", 100) in refs
    assert all(m.score >= 82 for m in ms)


def test_no_false_positive_on_french_or_unrelated_arabic():
    idx = VerseIndex(VERSES)
    segs = [seg(0, 5, "La patience est une vertu"), seg(5, 9, "ذهب الولد الى المدرسة صباحا مع اخيه الصغير")]
    assert detect(segs, idx) == []


def test_short_verse():
    idx = VerseIndex(VERSES)
    ms = detect([seg(0, 3, "قل هو الله احد")], idx)
    assert [m.ref for m in ms] == ["112:1"]


def test_formula_in_several_verses_is_ambiguous_not_firm():
    vs = [dict(v) for v in VERSES] + [
        {
            "surah": 5,
            "ayah": 120,
            "surah_name": "Al-Ma'ida",
            "text": "لله ملك السماوات والأرض وما فيهن وهو على كل شيء قدير",
            "fr": "",
        },
        {"surah": 11, "ayah": 4, "surah_name": "Hud", "text": "الى الله مرجعكم وهو على كل شيء قدير", "fr": ""},
    ]
    for v in vs:
        v["norm"] = normalize(v["text"])
    idx = VerseIndex(vs)
    ms = detect([seg(0, 3, "وهو على كل شيء قدير")], idx)
    assert ms and all(m.confidence in ("ambigu", "court") for m in ms)
    assert not any(m.confidence == "sûr" for m in ms)


# ------------------------------------------------------------------ detection via the French translation

VERSES_FR = VERSES + [
    {
        "surah": 65,
        "ayah": 3,
        "surah_name": "At-Talaq",
        "text": "وَمَن يَتَوَكَّلْ عَلَى اللَّهِ فَهُوَ حَسْبُهُ",
        "fr": "Et quiconque place sa confiance en Allah, Il lui suffit. Allah atteint ce qu'Il se propose, et Allah a assigné à chaque chose sa mesure.",
    },
    {
        "surah": 2,
        "ayah": 286,
        "surah_name": "Al-Baqara",
        "text": "لَا يُكَلِّفُ اللَّهُ نَفْسًا إِلَّا وُسْعَهَا",
        "fr": "Allah n'impose à aucune âme une charge supérieure à sa capacité.",
    },
]
for v in VERSES_FR:
    v["norm"] = normalize(v["text"])


def test_texte_francais_transcrit_est_detecte():
    """The reported case: the recitation transcribed in French (Whisper) yielded no verse."""
    from sada.pipeline.verses_fr import FrenchIndex

    idx = VerseIndex(VERSES_FR)
    assert len(idx.fr) > 0 and len(idx.fr) <= len(FrenchIndex(VERSES_FR))
    segs = [
        seg(0, 6, "arrêtons-nous sur ce verset grandiose de sourate At-Talaq"),
        seg(6, 14, "où Allah dit : quiconque place sa confiance en Allah, Il lui suffit"),
        seg(14, 20, "Allah atteint ce qu'Il se propose, et Allah a assigné à chaque chose sa mesure"),
    ]
    ms = detect(segs, idx)
    assert [m.ref for m in ms] == ["65:3"], ms
    m = ms[0]
    assert m.via == "francais" and m.confidence == "trad"
    assert m.start == 0 and m.end == 20
    assert "confiance" in m.heard


def test_traduction_fidele_en_francais_litteral():
    idx = VerseIndex(VERSES_FR)
    ms = detect([seg(30, 38, "Allah n'impose à aucune âme une charge supérieure à sa capacité")], idx)
    assert [m.ref for m in ms] == ["2:286"], ms


def test_pas_de_faux_positif_sur_une_khutba_francaise_ordinaire():
    """The pitfall seen on the real recording: nearby religious text but not a verse."""
    idx = VerseIndex(VERSES_FR)
    segs = [
        seg(
            0,
            8,
            "Ne craignez pas l'avenir et ne désespérez jamais de la délivrance, même si toutes les portes vous semblent fermées",
        ),
        seg(20, 28, "la volonté absolue d'Allah : son ordre s'accomplit inévitablement et rien ne peut l'entraver"),
        seg(40, 48, "les épreuves sont limitées, l'affliction a une fin déjà programmée"),
    ]
    assert detect(segs, idx) == []


def test_citation_francaise_puis_recitation_arabe_sont_deux_occurrences():
    """If the imam translates then recites, these are two utterances: each has its own timestamp."""
    idx = VerseIndex(VERSES_FR)
    v = [x for x in VERSES_FR if x["surah"] == 65 and x["ayah"] == 3][0]
    segs = [
        seg(0, 8, "quiconque place sa confiance en Allah, Il lui suffit, et Allah a assigné à chaque chose sa mesure"),
        seg(80, 90, v["text"]),
    ]
    ms = detect(segs, idx)
    assert [(m.ref, m.via) for m in ms] == [("65:3", "francais"), ("65:3", "arabe")], ms


def test_segment_mixte_ne_double_pas_la_detection():
    idx = VerseIndex(VERSES_FR)
    segs = [seg(0, 10, "Il dit « وَمَنْ يَتَوَكَّلْ عَلَى اللَّهِ فَهُوَ حَسْبُهُ » puis commente : la confiance porte ses fruits")]
    assert len(detect(segs, idx)) <= 1


def test_normalisation_francaise():
    from sada.pipeline.verses_fr import content_words, norm_fr

    assert norm_fr("À QUICONQUE place sa confiance… l'Allah !") == "quiconque place confiance allah"
    assert content_words("Allah a assigné à chaque chose sa mesure") == ["assigne", "chaque", "mesure"]


def test_review_ai_sans_modele_ne_change_rien(monkeypatch):
    from sada.pipeline import llm
    from sada.pipeline.verses import review_ai

    monkeypatch.setattr(llm, "enabled", lambda: False)
    ms = [{"confidence": "faible", "heard": "كلام", "ref": "1:1", "verse_text": "x", "verse_fr": "y"}]
    assert review_ai(ms) == ms


def test_review_ai_garde_ou_rejette_les_candidats(monkeypatch):
    from sada.pipeline import llm
    from sada.pipeline.verses import review_ai, shown

    monkeypatch.setattr(llm, "enabled", lambda: True)
    monkeypatch.setattr(llm, "ask_json", lambda *a, **k: {"keep": [1]})
    base = {"heard": "texte entendu assez long pour une citation", "verse_text": "x", "verse_fr": "y"}
    ms = [{**base, "confidence": "trad", "ref": "2:1"}, {**base, "confidence": "trad", "ref": "3:1"}]
    out = review_ai(ms)
    assert [m["confidence"] for m in out] == ["rejete", "ia"]
    assert [m["ref"] for m in shown(out)] == ["3:1"]


# ------------------------------------------------------------------ pieces of verses said for themselves

PIECES = [
    {
        "surah": 18,
        "ayah": 17,
        "text": "وترى الشمس إذا طلعت تزاور عن كهفهم ذات اليمين وإذا غربت تقرضهم ذات الشمال وهم في فجوة منه ذلك من آيات "
        "الله من يهد الله فهو المهتد ومن يضلل فلن تجد له وليا مرشدا",
    },
    {"surah": 12, "ayah": 51, "text": "قالت امرأت العزيز الآن حصحص الحق أنا راودته عن نفسه وإنه لمن الصادقين"},
    {"surah": 12, "ayah": 52, "text": "ذلك ليعلم أني لم أخنه بالغيب وأن الله لا يهدي كيد الخائنين"},
    {"surah": 64, "ayah": 13, "text": "الله لا إله إلا هو وعلى الله فليتوكل المؤمنون"},
    {"surah": 47, "ayah": 19, "text": "فاعلم أنه لا إله إلا الله واستغفر لذنبك وللمؤمنين والمؤمنات"},
]


def pieces():
    return VerseIndex([{**v, "norm": normalize(v["text"]), "surah_name": "", "fr": ""} for v in PIECES])


def refs(*said):
    return [m.ref for m in detect([seg(6 * i, 6 * i + 5, text) for i, text in enumerate(said)], pieces())]


def test_the_opening_of_a_khutba_names_no_verse():
    assert refs("ومن يضلل فلن تجد له وليا مرشدا") == []
    assert refs("من يهده الله فلا مضل له ومن يضلل فلن تجد له وليا مرشدا وأشهد أن لا إله إلا الله ولي المتقين") == []
    assert refs("سبحانه لا يهدي كيد الخائنين") == []


def test_a_piece_of_a_verse_counts_when_it_is_announced_or_recited_with_its_neighbour():
    assert refs("قال الله تعالى وأن الله لا يهدي كيد الخائنين") == ["12:52"]
    assert refs("يقول الله تعالى", "وأن الله لا يهدي كيد الخائنين") == ["12:52"]
    assert refs(PIECES[1]["text"], "وأن الله لا يهدي كيد الخائنين") == ["12:51", "12:52"]


def test_a_whole_verse_is_found_whatever_formula_it_holds():
    for verse in PIECES:
        assert refs(verse["text"]) == [f"{verse['surah']}:{verse['ayah']}"]


def test_the_review_never_chooses_between_verses_that_say_the_same():
    from sada.pipeline.verses import for_display, shown

    m = {"ref": "2:1", "start": 0, "heard": "كلام مشترك بين آيات", "confidence": "ia", "candidates": ["2:1", "3:1"]}
    assert shown([m]) == [] and shown([m], ambiguous=True)[0]["ambiguous"] and for_display([m])[0]["ambiguous"]
    assert for_display([{**m, "confidence": "rejete"}]) == []
