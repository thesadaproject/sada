"""Traitement automatique d'après-direct : session terminée -> pipeline -> import."""

import datetime as dt
import json

from sada import runs
from sada.backoffice import traitement


def _run(tmp_path, run_id, sessions):
    rd = tmp_path / "state" / run_id
    rd.mkdir(parents=True)
    runs.write(rd, {"run_id": run_id, "recordings": ["live.mkv"], "sessions": sessions})
    return rd


def _now_id(h=1):
    return (dt.datetime.now() - dt.timedelta(hours=h)).strftime("%Y%m%d_%H%M%S")


def _transcrit(tmp_path, run_id, idx):
    d = tmp_path / "out" / run_id / runs.session_dir(idx)
    d.mkdir(parents=True)
    (d / "transcript.json").write_text(json.dumps({"segments": []}))


def test_selection(tmp_path, mosque_db):
    conn, m = mosque_db
    rid = _now_id()
    _run(
        tmp_path,
        rid,
        [
            {"index": 0, "status": "done", "planned": "13:30"},
            {"index": 1, "status": "janaza"},
            {"index": 2, "status": "live"},
            {"index": 3, "status": "done", "planned": "14:30"},
        ],
    )
    _transcrit(tmp_path, rid, 3)
    old = _now_id(24 * 10)
    _run(tmp_path, old, [{"index": 0, "status": "done"}])
    assert [(rd.name, i) for rd, i in traitement.a_traiter(conn, m)] == [(rid, 0)]


def test_le_backoffice_lit_un_run_dans_le_sous_dossier_state_du_slug(tmp_path, mosque_db):
    conn, _m = mosque_db
    rid = _now_id()
    state = tmp_path / "data" / "state" / "dev"
    rd = state / rid
    rd.mkdir(parents=True)
    runs.write(
        rd,
        {
            "run_id": rid,
            "recordings": ["live.mkv"],
            "sessions": [{"index": 0, "status": "done", "kind": "tarawih"}],
        },
    )
    mosque = {
        "id": 1,
        "slug": "dev",
        "state_dir": str(state),
        "output_dir": str(tmp_path / "data" / "output"),
    }

    assert traitement.a_traiter(conn, mosque) == [(rd, 0)]


def test_succes_echec_relance(tmp_path, monkeypatch, mosque_db):
    conn, m = mosque_db
    rid = _now_id()
    _run(tmp_path, rid, [{"index": 0, "status": "done", "planned": "13:30"}])
    imports = []
    monkeypatch.setattr(traitement.importer, "import_run", lambda c, mo, r, log=print: imports.append(r))

    def echoue(conn, mosque, cmd, run_dir, idx):
        return 1, "boum\nCUDA out of memory"

    monkeypatch.setattr(traitement, "_lancer", echoue)
    assert traitement.tour(conn, m, log=lambda *_: None) == 1
    e = traitement.lire(conn, m, rid)["0"]
    assert e["etat"] == "echec" and e["erreur"] == "CUDA out of memory"
    assert traitement.a_traiter(conn, m) == []  # un échec ne repart pas seul

    traitement.relancer(conn, m, rid, 0)
    assert traitement.lire(conn, m, rid)["0"]["etat"] == "attente"

    def reussit(conn, mosque, cmd, run_dir, idx):
        _transcrit(tmp_path, rid, 0)
        return 0, ""

    monkeypatch.setattr(traitement, "_lancer", reussit)
    traitement.tour(conn, m, log=lambda *_: None)
    assert traitement.lire(conn, m, rid)["0"]["etat"] == "termine" and imports == [rid]
    items = traitement.liste(conn, m)
    assert items[0]["etat"] == "termine" and items[0]["run"] == rid


def test_le_pipeline_recoit_le_logo_et_les_couleurs_de_la_mosquee(tmp_path, monkeypatch, mosque_db):
    conn, base = mosque_db
    png = tmp_path / "logo.png"
    from PIL import Image

    Image.new("RGB", (64, 64), (20, 80, 40)).save(png)
    m = {
        **base,
        "logo_path": "data/backoffice/logos/m.png",
        "brand_green": "#1E7A3C",
        "brand_gold": "#C8A96A",
    }
    rid = _now_id()
    _run(tmp_path, rid, [{"index": 0, "status": "done", "planned": "13:30"}])
    from sada.backoffice import branding

    monkeypatch.setattr(branding, "path_for", lambda mosque: png)
    monkeypatch.setattr(traitement.importer, "import_run", lambda c, mo, r, log=print: None)
    vus = []

    def reussit(conn, mosque, cmd, run_dir, idx):
        vus.append(cmd)
        _transcrit(tmp_path, rid, 0)
        return 0, ""

    monkeypatch.setattr(traitement, "_lancer", reussit)
    traitement.tour(conn, m, log=lambda *_: None)
    cmd = vus[0]
    assert cmd[cmd.index("--logo") + 1] == str(png)
    assert cmd[cmd.index("--brand-green") + 1] == "#1E7A3C"
    assert cmd[cmd.index("--brand-gold") + 1] == "#C8A96A"
    assert traitement.lire(conn, m, rid)["0"]["etat"] == "termine"


def test_sans_logo_ni_couleurs_aucune_option_d_habillage(tmp_path, monkeypatch, mosque_db):
    conn, m = mosque_db
    rid = _now_id()
    _run(tmp_path, rid, [{"index": 0, "status": "done", "planned": "13:30"}])
    monkeypatch.setattr(traitement.importer, "import_run", lambda c, mo, r, log=print: None)
    vus = []

    def reussit(conn, mosque, cmd, run_dir, idx):
        vus.append(cmd)
        _transcrit(tmp_path, rid, 0)
        return 0, ""

    monkeypatch.setattr(traitement, "_lancer", reussit)
    traitement.tour(conn, m, log=lambda *_: None)
    assert not {"--logo", "--brand-green", "--brand-gold"} & set(vus[0])


def test_reprise_apres_coupure(tmp_path, mosque_db):
    conn, m = mosque_db
    rid = _now_id()
    _run(tmp_path, rid, [{"index": 0, "status": "done"}])
    traitement._maj(conn, m, rid, 0, etat="en_cours")
    traitement.reprendre(conn, m)
    assert traitement.lire(conn, m, rid)["0"]["etat"] == "attente"


def test_an_old_state_file_is_adopted_once_then_set_aside(tmp_path, mosque_db):
    conn, m = mosque_db
    rid = _now_id()
    rd = _run(tmp_path, rid, [{"index": 0, "status": "done"}])
    (rd / traitement.FICHIER).write_text(
        json.dumps({"0": {"etat": "echec", "erreur": "boum", "fin": "2026-11-15T12:00:00"}})
    )
    got = traitement.lire(conn, m, rid)["0"]
    assert got["etat"] == "echec" and got["erreur"] == "boum" and got["fin"] == "2026-11-15T12:00:00"
    assert not (rd / traitement.FICHIER).exists() and (rd / (traitement.FICHIER + ".imported")).exists()
    assert traitement.lire(conn, m, rid)["0"]["etat"] == "echec"  # now read from the table


def test_relance_refusee(tmp_path, mosque_db):
    conn, m = mosque_db
    rid = _now_id()
    _run(tmp_path, rid, [{"index": 0, "status": "janaza"}])
    for args in ((rid, 0), ("x", 0), (rid, 5)):
        try:
            traitement.relancer(conn, m, *args)
        except (ValueError, FileNotFoundError):
            continue
        raise AssertionError(args)


def test_liste_exposes_the_current_step_and_its_start(tmp_path, mosque_db):
    conn, m = mosque_db
    rid = _now_id()
    _run(tmp_path, rid, [{"index": 0, "status": "done"}])
    traitement._maj(
        conn, m, rid, 0, etat="en_cours", debut="2026-11-15T12:00:00", step="clips", step_at="2026-11-15T13:30:00"
    )
    item = traitement.liste(conn, m)[0]
    assert item["step"] == "clips" and item["step_at"] == "2026-11-15T13:30:00"
