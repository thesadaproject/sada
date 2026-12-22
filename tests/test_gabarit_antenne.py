"""Le gabarit importé à l'antenne, avec un rendu factice : ce qui compte ici est la décision.

Un faux rendu (aucun navigateur) permet de vérifier ce qui est vraiment fragile : un écran qui ne
change pas n'est pas redessiné, l'entracte l'est une fois par seconde, un échec répété ramène au
dessin du moteur, et une image n'est jamais réécrite sans raison.
"""

from __future__ import annotations

from PIL import Image

from sada.gabarit_antenne import BANDEAUX, ECRANS, AntenneGabarit


class FauxRendu:
    """Tient le compte des rendus ; rend une image 1280×720 d'une couleur propre à l'écran."""

    instances: list = []

    def __init__(self, cfg):
        self.appels: list[str] = []
        self.transparents: list[str] = []
        self.demarre = False
        self.ferme = False
        self.echoue = False
        FauxRendu.instances.append(self)

    def start(self):
        self.demarre = True

    def close(self):
        self.ferme = True

    def image(self, page, variables=None, omit_background=False):
        self.appels.append(page)
        if omit_background:
            self.transparents.append(page)
        if self.echoue:
            raise RuntimeError("navigateur tombé")
        import io

        index = [PAGES[e] for e in ECRANS].index(page) if page in PAGES.values() else 0
        couleur = tuple((index * 40 + 20,) * 3)
        out = io.BytesIO()
        Image.new("RGB", (1280, 720), couleur).save(out, "PNG")
        return out.getvalue()


PAGES = {e: f"<html><!-- écran {e} --></html>" for e in ECRANS}
PAGES_BANDEAU = {e: f"<html><!-- bandeau {e} --></html>" for e in BANDEAUX}


def antenne(monkeypatch, **kw):
    antenne = AntenneGabarit(object(), FauxRendu, **kw)
    antenne.page = PAGES
    return antenne


def test_sans_fichier_importe_le_dessin_du_moteur_reste(monkeypatch):
    appels: list = []
    a = AntenneGabarit(
        object(), FauxRendu, fetch=lambda url, token: {"present": False, "pages": {}}, log_fn=appels.append
    )
    assert a.charger("http://bo", 0) is False
    assert a.actif is False
    assert a.image("avant") is None
    assert any("no file imported" in m for m in appels)


def test_le_fichier_importe_est_bien_lu_et_signale(monkeypatch):
    appels: list = []
    reponse = {"present": True, "nom": "Mosquée d'essai", "pages": PAGES, "variables": {"arabe_khutba": "خطبة"}}
    a = AntenneGabarit(object(), FauxRendu, fetch=lambda url, token: reponse, log_fn=appels.append)
    assert a.charger("http://bo", 0) is True
    assert a.actif is True
    assert a._variables["arabe_khutba"] == "خطبة"
    assert any("this file will be shown on air" in m for m in appels)


def test_un_back_office_muet_n_empeche_pas_le_direct():
    def tombe(url, token):
        raise OSError("connexion refusée")

    appels: list = []
    a = AntenneGabarit(object(), FauxRendu, fetch=tombe, log_fn=appels.append)
    assert a.charger("http://bo", 0) is False
    assert a.image("avant") is None
    assert any("unreachable" in m for m in appels)


def test_un_ecran_qui_ne_change_pas_n_est_pas_redessine(monkeypatch):
    a = antenne(monkeypatch)
    a.image("avant")
    a.image("avant")
    a.image("avant")
    assert len(FauxRendu.instances[-1].appels) == 1


def test_l_entracte_se_redessine_une_fois_par_seconde(monkeypatch):
    a = antenne(monkeypatch)
    a.image("entracte")
    valeurs = {"entracte": iter(["12:00:00", "12:00:00", "12:00:01", "12:00:01"])}

    def fausse_heure():
        return next(valeurs["entracte"])

    monkeypatch.setattr("sada.gabarit_antenne.time.strftime", lambda _f: fausse_heure())
    a._dernieres.clear()
    a.image("entracte")
    a.image("entracte")
    a.image("entracte")
    a.image("entracte")
    assert len(FauxRendu.instances[-1].appels) == 3


def test_chaque_ecran_donne_une_image_differente(monkeypatch):
    a = antenne(monkeypatch)
    images = {e: a.image(e) for e in ECRANS}
    assert all(images.values())
    assert len(set(images.values())) == len(ECRANS)


def test_trois_echecs_de_suite_ramenent_au_dessin_du_moteur(monkeypatch):
    appels: list = []
    a = antenne(monkeypatch, log_fn=appels.append)
    a.image("avant")
    FauxRendu.instances[-1].echoue = True
    assert a.image("priere") is None
    assert a.image("priere") is None
    assert a.image("priere") is None
    assert a.actif is False
    assert any("three failures" in m for m in appels)


def test_la_fermeture_ferme_le_navigateur_de_rendu(monkeypatch):
    a = antenne(monkeypatch)
    a.image("avant")
    rendu = FauxRendu.instances[-1]
    a.fermer()
    assert rendu.ferme is True
    assert a._rendu is None


def test_l_instant_de_l_ecran_est_stable_hors_entracte(monkeypatch):
    a = antenne(monkeypatch)
    assert a.variable_de_l_instant("avant") == ""
    avant = a.variable_de_l_instant("entracte")
    assert len(avant) == 8 and avant.count(":") == 2


def _pages_bannieres():
    return {**PAGES, **PAGES_BANDEAU}


def test_un_bandeau_fourni_est_signale(monkeypatch):
    appels: list = []
    reponse = {
        "present": True,
        "nom": "Mosquée d'essai",
        "pages": _pages_bannieres(),
        "variables": {"arabe_khutba": "خطبة", "arabe_dars": "درس"},
    }
    a = AntenneGabarit(object(), FauxRendu, fetch=lambda url, token: reponse, log_fn=appels.append)
    assert a.charger("http://bo", 0) is True
    assert any("also provides the live banner" in m and "khutba" in m and "dars" in m for m in appels)


def test_un_gabarit_sans_bandeau_reste_valide(monkeypatch):
    appels: list = []
    reponse = {"present": True, "nom": "Mosquée d'essai", "pages": PAGES, "variables": {}}
    a = AntenneGabarit(object(), FauxRendu, fetch=lambda url, token: reponse, log_fn=appels.append)
    assert a.charger("http://bo", 0) is True
    assert a.actif is True
    assert not any("also provides the live banner" in m for m in appels)
    # pas de section bandeau dans le fichier : le moteur dessine son propre bandeau
    assert a.image("khutba") is None


def test_l_ecran_avant_s_adapte_au_cours_qui_commence(monkeypatch):
    from types import SimpleNamespace

    a = antenne(monkeypatch)
    a._variables = {"nom": "Mosquée d'essai", "arabe_khutba": "خطبة", "arabe_dars": "درس"}
    m_dars = SimpleNamespace(event={"title": "Tafsir", "kind": "dars"}, next_event=None, planned=None)
    v = a.valeurs("avant", m_dars)
    assert v["titre"] == "Tafsir"
    assert v["cours"] == "Tafsir"
    assert v["arabe"] == "درس"
    khutba = a.valeurs("avant", SimpleNamespace(event=None, next_event=None, planned=None))
    assert khutba["titre"] == ""  # le titre de la mosquée (ici aucun) : la khutba garde son écran
    assert khutba["arabe"] == "خطبة"


def test_l_ecran_avant_se_redessine_quand_la_seance_change(monkeypatch):
    from types import SimpleNamespace

    a = antenne(monkeypatch)
    m1 = SimpleNamespace(event={"title": "Cours A", "kind": "dars"}, next_event=None, planned=None)
    m2 = SimpleNamespace(event={"title": "Cours B", "kind": "dars"}, next_event=None, planned=None)
    assert a.image("avant", m1) is not None
    assert a.image("avant", m1) is not None  # même séance : pas de nouveau rendu
    assert a.image("avant", m2) is not None  # autre séance : nouveau rendu
    assert len(FauxRendu.instances[-1].appels) == 2


def test_le_bandeau_est_rendu_en_fond_transparent(monkeypatch):
    a = antenne(monkeypatch)
    a.page = _pages_bannieres()
    assert a.image("khutba") is not None
    rendu = FauxRendu.instances[-1]
    assert PAGES_BANDEAU["khutba"] in rendu.transparents
    a.image("avant")
    assert PAGES["avant"] not in rendu.transparents  # l'écran plein reste opaque


def test_le_bandeau_change_avec_la_seance(monkeypatch):
    from types import SimpleNamespace

    a = antenne(monkeypatch)
    a.page = _pages_bannieres()
    m1 = SimpleNamespace(
        event={"title": "Cours A", "speaker": "Ustadh X", "series": "Série", "session_no": 1},
        next_event=None,
        planned=None,
    )
    m2 = SimpleNamespace(
        event={"title": "Cours B", "speaker": "Ustadh Y", "series": "Série", "session_no": 2},
        next_event=None,
        planned=None,
    )
    assert a.image("dars", m1) is not None
    assert a.image("dars", m1) is not None  # même séance : pas de nouveau rendu
    assert a.image("dars", m2) is not None  # autre séance : nouveau rendu
    assert len(FauxRendu.instances[-1].appels) == 2


def test_les_valeurs_du_bandeau_comprennent_titre_ligne2_et_orateur(monkeypatch):
    from types import SimpleNamespace

    a = antenne(monkeypatch)
    a._variables = {"nom": "Mosquée d'essai", "arabe_dars": "درس", "logo": "logo.png"}
    m = SimpleNamespace(
        event={"title": "Tafsir", "speaker": "Ustadh X", "series": "Série", "session_no": 3},
        next_event=None,
        planned=None,
    )
    v = a.valeurs("dars", m)
    assert v["titre"] == "Tafsir"
    assert v["orateur"] == "Ustadh X"
    assert v["serie"] == "Série"
    assert v["seance"] == "3"
    assert "Ustadh X" in v["ligne2"]
    assert "Série" in v["ligne2"] and "séance 3" in v["ligne2"]
    assert v["arabe"] == "درس"
    assert v["logo"] == "logo.png"


def test_every_documented_variable_has_a_value_on_air(monkeypatch):
    """`{date}` and `{jour}` went on air as such: the engine did not know them, only the preview did."""
    import datetime as dt

    from sada.gabarit_antenne import VARIABLES
    from sada.scenes import Moment

    a = antenne(monkeypatch)
    a._variables = {"nom": "Mosquée Exemple"}
    friday = dt.datetime(2026, 11, 20, 13, 0)
    v = a.valeurs("avant", Moment(now=friday, planned=friday.replace(minute=30)))
    assert set(v) == set(VARIABLES)
    assert (v["date"], v["jour"], v["heure"]) == ("vendredi 20 novembre 2026", "vendredi", "13 h 30")


def test_a_screen_is_redrawn_when_its_date_changes(monkeypatch):
    import datetime as dt

    from sada.scenes import Moment

    a = antenne(monkeypatch)
    day = dt.datetime(2026, 11, 20, 13, 0)
    a.image("priere", Moment(now=day))
    a.image("priere", Moment(now=day.replace(minute=5)))
    assert len(FauxRendu.instances[-1].appels) == 1
    a.image("priere", Moment(now=day + dt.timedelta(days=7)))
    assert len(FauxRendu.instances[-1].appels) == 2


def test_the_preview_shows_what_goes_on_air(monkeypatch):
    import datetime as dt

    from sada.backoffice import screens
    from sada.events import KHUTBA_TITLE
    from sada.scenes import Moment

    texts = {"logo": "", "nom": "Mosquée Exemple", "arabe_khutba": "خطبة", "arabe_priere": "صلاة", "arabe_dars": "درس"}
    now = dt.datetime(2026, 11, 20, 13, 0)
    ev = {"title": "Tafsir", "speaker": "Orateur Exemple", "series": "Série", "session_no": 3, "kind": "dars"}
    monkeypatch.setattr(screens.variables_ecran, "variables", lambda conn, mosque: texts)
    a = antenne(monkeypatch)
    a.cfg = type("Cfg", (), {"title": KHUTBA_TITLE})()
    a._variables = texts
    for event in (None, ev):
        moment = Moment(now=now, planned=now.replace(minute=30), event=event)
        monkeypatch.setattr(screens, "moment_reel", lambda mosque, conn, m=moment: m)
        for ecran in ECRANS + BANDEAUX:
            preview = screens.valeurs_apercu({"id": 1, "name": "Mosquée Exemple"}, ecran, conn=object())
            assert preview == a.valeurs(ecran, moment), ecran
