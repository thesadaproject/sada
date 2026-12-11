from sada.pipeline.notes import recitation_summary


def _m(surah, ayah, via="recitation", confidence="sûr", name="An-Najm"):
    return {"surah": surah, "ayah": ayah, "via": via, "confidence": confidence, "surah_name": name}


def test_transcript_ayahs_and_single_gaps_keep_one_passage():
    ms = [_m(1, a, name="Al-Faatiha") for a in (4, 5, 6, 7)]
    ms += [_m(53, a) for a in range(2, 27) if a not in (1, 19, 21)]
    ms += [_m(53, 1, via="arabe"), _m(53, 19, via="arabe")]
    assert recitation_summary(ms)["theme"] == "Sourates récitées : Al-Faatiha, An-Najm (1–26)."


def test_transcript_only_surah_and_weak_matches_are_ignored():
    ms = [_m(53, a) for a in (1, 2, 3)] + [
        _m(7, 71, via="arabe", name="Al-A'raaf"),
        _m(53, 9, via="arabe", confidence="faible"),
    ]
    assert recitation_summary(ms)["theme"] == "Sourates récitées : An-Najm (1–3)."
