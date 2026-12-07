"""Dossiers de sortie : un même dars n'est jamais rangé au même endroit pour deux mosquées."""

from __future__ import annotations

from conftest import RUN, one

from sada import paths
from sada.backoffice import db, importer
from sada.backoffice.models import Khutba, Mosque


def test_sortie_par_defaut_isolee_par_mosquee():
    # la mosquée d'origine garde le dossier du programme, les suivantes ont leur sous-dossier
    assert db.mosque_dirs({"id": 1, "slug": "test"})["output"] == paths.OUTPUT
    assert db.mosque_dirs({"id": 2, "slug": "pontoise"})["output"] == paths.OUTPUT / "pontoise"
    # un dossier réglé à la main reste tel quel ; l'état (écrit par le moteur) ne bouge pas
    d = db.mosque_dirs({"id": 2, "slug": "pontoise", "output_dir": "/x/sortie"})
    assert str(d["output"]) == "/x/sortie" and d["state"] == paths.STATE


def test_sortie_par_defaut_isolee_en_heberge(monkeypatch):
    monkeypatch.setenv("SADA_MODE", "hosted")
    monkeypatch.setenv("SADA_INSTANCE_FILE", "/nonexistent/instance.json")
    assert db.mosque_dirs({"id": 1, "slug": "test"})["output"] == paths.OUTPUT / "test"


def test_import_refuse_le_dossier_d_une_autre_mosquee(env):
    """Deux mosquées pointées sur le même dossier : la seconde n'écrase ni ne réindexe la première."""
    conn = env["conn"]
    m1 = one(conn, Mosque, id=env["mid"])
    autre = db.create_mosque(conn, "pontoise", "Pontoise", state_dir=m1["state_dir"], output_dir=m1["output_dir"])
    avant = one(conn, Khutba)
    logs = []
    res = importer.import_run(conn, one(conn, Mosque, id=autre), RUN, extract_video=False, log=logs.append)
    assert res["khutbas_new"] == 0 and res["skipped"], res
    assert any("folder shared" in x or "partagé" in x for x in logs), logs
    assert one(conn, Khutba, id=avant["id"])["mosque_id"] == env["mid"]
