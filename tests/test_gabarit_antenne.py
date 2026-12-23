"""The values put in the mosque's imported screen template: the same on air (Sada Studio) and in the previews."""

from __future__ import annotations

from sada.gabarit_antenne import BANDEAUX, ECRANS, valeurs_ecran


def values(ecran, texts, moment, title=""):
    return valeurs_ecran(ecran, moment, titre=title, mosquee=texts["nom"], textes=texts)


def test_l_ecran_avant_s_adapte_au_cours_qui_commence():
    from types import SimpleNamespace

    texts = {"nom": "Mosquée d'essai", "arabe_khutba": "خطبة", "arabe_dars": "درس"}
    m_dars = SimpleNamespace(event={"title": "Tafsir", "kind": "dars"}, next_event=None, planned=None)
    v = values("avant", texts, m_dars)
    assert v["titre"] == "Tafsir"
    assert v["cours"] == "Tafsir"
    assert v["arabe"] == "درس"
    khutba = values("avant", texts, SimpleNamespace(event=None, next_event=None, planned=None))
    assert khutba["titre"] == ""  # le titre de la mosquée (ici aucun) : la khutba garde son écran
    assert khutba["arabe"] == "خطبة"


def test_les_valeurs_du_bandeau_comprennent_titre_ligne2_et_orateur():
    from types import SimpleNamespace

    texts = {"nom": "Mosquée d'essai", "arabe_dars": "درس", "logo": "logo.png"}
    m = SimpleNamespace(
        event={"title": "Tafsir", "speaker": "Ustadh X", "series": "Série", "session_no": 3},
        next_event=None,
        planned=None,
    )
    v = values("dars", texts, m)
    assert v["titre"] == "Tafsir"
    assert v["orateur"] == "Ustadh X"
    assert v["serie"] == "Série"
    assert v["seance"] == "3"
    assert "Ustadh X" in v["ligne2"]
    assert "Série" in v["ligne2"] and "séance 3" in v["ligne2"]
    assert v["arabe"] == "درس"
    assert v["logo"] == "logo.png"


def test_every_documented_variable_has_a_value_on_air():
    """`{date}` and `{jour}` went on air as such: the engine did not know them, only the preview did."""
    import datetime as dt

    from sada.gabarit_antenne import VARIABLES
    from sada.scenes import Moment

    texts = {"nom": "Mosquée Exemple"}
    friday = dt.datetime(2026, 11, 20, 13, 0)
    v = values("avant", texts, Moment(now=friday, planned=friday.replace(minute=30)))
    assert set(v) == set(VARIABLES)
    assert (v["date"], v["jour"], v["heure"]) == ("vendredi 20 novembre 2026", "vendredi", "13 h 30")


def test_the_preview_shows_what_goes_on_air(monkeypatch):
    import datetime as dt

    from sada.backoffice import screens
    from sada.events import KHUTBA_TITLE
    from sada.scenes import Moment

    texts = {"logo": "", "nom": "Mosquée Exemple", "arabe_khutba": "خطبة", "arabe_priere": "صلاة", "arabe_dars": "درس"}
    now = dt.datetime(2026, 11, 20, 13, 0)
    ev = {"title": "Tafsir", "speaker": "Orateur Exemple", "series": "Série", "session_no": 3, "kind": "dars"}
    monkeypatch.setattr(screens.variables_ecran, "variables", lambda conn, mosque: texts)
    for event in (None, ev):
        moment = Moment(now=now, planned=now.replace(minute=30), event=event)
        monkeypatch.setattr(screens, "moment_reel", lambda mosque, conn, m=moment: m)
        for ecran in ECRANS + BANDEAUX:
            preview = screens.valeurs_apercu({"id": 1, "name": "Mosquée Exemple"}, ecran, conn=object())
            assert preview == values(ecran, texts, moment, KHUTBA_TITLE), ecran
