"""Import d'une vidéo enregistrée hors direct : envoi -> run d'une session -> file de traitement."""

import json
import subprocess
from pathlib import Path

import pytest
from conftest import client, one

from sada import runs
from sada.backoffice import importer, models, traitement
from sada.pipeline import binaries

URL = "/api/v1/imports/video"


def _video(tmp_path: Path, son: bool = True) -> bytes:
    ff = binaries.find_ffmpeg()
    if not ff:
        pytest.skip("ffmpeg absent")
    out = tmp_path / ("v.mp4" if son else "muet.mp4")
    cmd = [ff, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=2"]
    if son:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-shortest"]
    subprocess.run(cmd + [str(out)], check=True)
    return out.read_bytes()


def _post(c, data, **q):
    q.setdefault("filename", "cours.mp4")
    return c.post(URL, params=q, content=data, headers={"X-CSRF": c.csrf, "content-type": "application/octet-stream"})


def test_import_cree_un_run_en_file(env, tmp_path):
    c = client(env, "admin")
    r = _post(
        c, _video(tmp_path), kind="dars", title="Tafsir Al-Kahf", speaker="Imam X", session_no="3", date="2026-11-03"
    )
    assert r.status_code == 200, r.text
    rid = r.json()["run"]
    assert rid.startswith("20261103_")
    rd = env["root"] / "state" / rid
    data = runs.load(rd / runs.SESSIONS)
    s = data["sessions"][0]
    assert s["status"] == "done" and s["kind"] == "dars" and s["title"] == "Tafsir Al-Kahf" and s["session_no"] == 3
    assert 1.5 < s["end_pos"] < 2.5
    assert Path(data["recordings"][0]).exists()
    mo = one(env["conn"], models.Mosque)
    assert traitement.lire(env["conn"], mo, rid)["0"]["etat"] == "attente"
    assert (rd, 0) in traitement.a_traiter(env["conn"], mo)  # pris malgré une date ancienne
    assert importer.khutba_label(dict(s, index=0)).endswith("Tafsir Al-Kahf · séance 3")


@pytest.mark.parametrize(
    "q, data_kind, msg",
    [
        ({"filename": "a.exe"}, "ok", "format"),
        ({"kind": "fete"}, "ok", "type"),
        ({"date": "2999-01-01"}, "ok", "future"),
        ({"session_no": "trois"}, "ok", "number"),
        ({}, "muet", "sound"),
        ({}, "texte", "not a valid video"),
        ({}, "vide", "Empty file"),
    ],
)
def test_import_refuse(env, tmp_path, q, data_kind, msg):
    c = client(env, "admin")
    data = {"ok": b"x" * 10 if q else None, "muet": None, "texte": b"pas une video", "vide": b""}[data_kind]
    if data_kind == "muet":
        data = _video(tmp_path, son=False)
    if data is None:
        data = b"x"
    r = _post(c, data, **q)
    assert r.status_code == 422 and msg in r.text, r.text
    sortie = Path(one(env["conn"], models.Mosque)["output_dir"])
    assert not any((d / "source").exists() for d in sortie.iterdir())  # rien ne reste d'un refus


def test_import_droits_et_csrf(env, tmp_path):
    vid = b"x"
    sans = client(env, "admin")
    r = sans.post(URL, params={"filename": "a.mp4"}, content=vid)
    assert r.status_code == 403
    assert _post(client(env, "imam"), vid).status_code == 403


def test_audit(env, tmp_path):
    c = client(env, "admin")
    assert _post(c, _video(tmp_path), title="Cours").status_code == 200
    a = one(env["conn"], models.Audit, action="import.video")
    assert a and "Cours" in a["details"]
    json.loads(a["details"])


# --- envoi par morceaux (limite de 100 Mo du proxy Cloudflare) ---------------------------------------

UP = "/api/v1/imports/video/uploads"


def _ouvrir(c, taille, **meta):
    meta.setdefault("filename", "cours.mp4")
    meta.setdefault("title", "Cours")
    return c.post(UP, json={**meta, "size": str(taille)}, headers={"X-CSRF": c.csrf})


def _morceau(c, uid, offset, data):
    return c.put(
        f"{UP}/{uid}",
        params={"offset": offset},
        content=data,
        headers={"X-CSRF": c.csrf, "content-type": "application/octet-stream"},
    )


def test_envoi_par_morceaux_avec_reprise(env, tmp_path):
    c = client(env, "admin")
    vid = _video(tmp_path)
    r = _ouvrir(c, len(vid), kind="dars", date="2026-11-03")
    assert r.status_code == 200, r.text
    uid = r.json()["id"]
    assert r.json()["chunk"] <= 90 * 1024**2
    cut = len(vid) // 2
    assert _morceau(c, uid, 0, vid[:cut]).json()["received"] == cut
    # reprise : un morceau rejoué à un mauvais offset est refusé et dit où reprendre
    r = _morceau(c, uid, 0, vid[:cut])
    assert r.status_code == 409 and r.json()["received"] == cut
    assert c.get(f"{UP}/{uid}").json()["received"] == cut
    assert _morceau(c, uid, cut, vid[cut:]).json()["received"] == len(vid)
    r = c.post(f"{UP}/{uid}/complete", headers={"X-CSRF": c.csrf})
    assert r.status_code == 200, r.text
    rid = r.json()["run"]
    assert rid.startswith("20261103_")
    rd = env["root"] / "state" / rid
    data = runs.load(rd / runs.SESSIONS)
    assert Path(data["recordings"][0]).read_bytes() == vid
    assert traitement.lire(env["conn"], one(env["conn"], models.Mosque), rid)["0"]["etat"] == "attente"
    assert one(env["conn"], models.Audit, action="import.video")
    assert c.get(f"{UP}/{uid}").status_code == 404  # l'envoi est clos


def test_envoi_incomplet_ou_trop_gros(env, tmp_path):
    c = client(env, "admin")
    uid = _ouvrir(c, 100).json()["id"]
    assert _morceau(c, uid, 0, b"x" * 40).json()["received"] == 40
    assert c.post(f"{UP}/{uid}/complete", headers={"X-CSRF": c.csrf}).status_code == 409
    r = _morceau(c, uid, 40, b"x" * 61)  # dépasse la taille annoncée
    assert r.status_code == 422
    assert c.get(f"{UP}/{uid}").json()["received"] == 40  # le morceau refusé n'a rien laissé


def test_envoi_refus_et_droits(env, tmp_path):
    c = client(env, "admin")
    assert _ouvrir(c, 10, filename="a.exe").status_code == 422
    assert _ouvrir(c, 0).status_code == 422
    assert _ouvrir(c, 51 * 1024**3).status_code == 422
    assert _ouvrir(client(env, "imam"), 10).status_code == 403
    assert c.post(UP, json={"size": "10", "filename": "a.mp4"}).status_code == 403  # pas de CSRF
    uid = _ouvrir(c, 10).json()["id"]
    assert _morceau(c, "../etc", 0, b"x").status_code == 404
    assert c.delete(f"{UP}/{uid}", headers={"X-CSRF": c.csrf}).status_code == 200
    assert c.get(f"{UP}/{uid}").status_code == 404
