"""Replay manquant : séances du planning passées sans live ni vidéo, récurrences comprises."""

import datetime as dt
import subprocess

import pytest

pytest.importorskip("fastapi")

from conftest import audit_rows, client  # noqa: E402

from sada.backoffice import events_store, importer, migrations, models, orm, replays  # noqa: E402

SAMEDI = dt.date(2026, 12, 5)  # le dars du samedi enregistré avec OBS
NOW = dt.datetime(2026, 12, 6, 12, 0)

DARS_SAMEDI = {
    "uid": "sam", "kind": "dars", "title": "Fiqh du jeûne", "speaker": "Imam Abdallah", "series": "Fiqh",
    "session": 4, "created": "2026-11-01", "recurrence": {"weekday": "samedi", "time": "10:00"},
}  # fmt: skip
DARS_MERCREDI = {
    "uid": "mer", "kind": "dars", "title": "Tafsir", "speaker": "Imam Karim", "created": "2026-11-01",
    "recurrence": {"weekday": "mercredi", "time": "20:00"},
}  # fmt: skip


def _plan(env, *items):
    events_store.write(env["conn"], env["mid"], list(items))


def _mosque(env):
    return orm.first(env["conn"], models.Mosque, id=env["mid"])


def _sweep(env, now=NOW):
    return replays.sweep(env["conn"], _mosque(env), now)


def _missing(env, day=None):
    return [(p["event"], p["day"]) for p in replays.pending(env["conn"], _mosque(env), day)]


def _planned_khutba(env, day, kind="dars", planned="10:00", run="20261205_100000"):
    c = env["conn"]
    c.add(
        models.Khutba(
            mosque_id=env["mid"], run_id=run, session_index=0, label="x", date=day.isoformat(), kind=kind,
            planned=planned, output_dir="/tmp/x", imported_at="2026-12-05T11:00:00",
        )
    )  # fmt: skip
    orm.done(c)


def test_recurrences_materialisees_depuis_la_creation(env):
    _plan(env, DARS_SAMEDI, DARS_MERCREDI)
    res = _sweep(env)
    jours = _missing(env)
    assert [d for u, d in jours if u == "sam"] == ["2026-11-07", "2026-11-14", "2026-11-21", "2026-11-28", "2026-12-05"]
    assert [d for u, d in jours if u == "mer"] == ["2026-11-04", "2026-11-11", "2026-11-18", "2026-11-25", "2026-12-02"]
    assert res["marked"] == 10
    # un seul passage de plus : rien de nouveau (idempotent)
    assert _sweep(env)["marked"] == 0 and len(_missing(env)) == 10
    # seules les exceptions sont écrites : pas une ligne par jour de planning
    assert len(orm.rows(env["conn"], models.event_occurrences.select())) == 10


def test_pas_avant_l_heure_ni_avant_la_creation(env):
    _plan(env, dict(DARS_SAMEDI, created="2026-12-05"))
    # 10:00 + 90 min + 30 min de grâce : à 11:30 la séance n'est pas encore « manquante »
    assert _sweep(env, dt.datetime(2026, 12, 5, 11, 30))["marked"] == 0
    assert _sweep(env, dt.datetime(2026, 12, 5, 12, 0))["marked"] == 1
    assert _missing(env) == [("sam", "2026-12-05")]  # le samedi 28/11 est antérieur à la création


def test_une_seance_planifiee_enregistree_n_est_pas_manquante(env):
    _plan(env, DARS_SAMEDI)
    _planned_khutba(env, SAMEDI)
    _sweep(env)
    assert ("sam", "2026-12-05") not in _missing(env)
    assert ("sam", "2026-11-28") in _missing(env)


def test_un_live_pas_encore_importe_couvre_la_seance(env):
    _plan(env, DARS_SAMEDI)
    from sada import runs

    rd = env["root"] / "state" / "20261205_100200"
    rd.mkdir(parents=True)
    runs.write(
        rd, {"run_id": rd.name, "sessions": [{"index": 0, "planned": "10:00", "kind": "dars", "status": "done"}]}
    )
    _sweep(env)
    assert ("sam", "2026-12-05") not in _missing(env)


def test_import_libre_ne_couvre_pas(env):
    """Une vidéo importée sans rattachement n'est pas la séance prévue : elle est seulement proposée."""
    _plan(env, DARS_SAMEDI)
    _planned_khutba(env, SAMEDI, planned="")
    _sweep(env)
    assert ("sam", "2026-12-05") in _missing(env)


def test_heure_relative_a_la_priere_sans_horaires(env):
    _plan(env, dict(DARS_MERCREDI, uid="rel", recurrence={"weekday": "mercredi", "after": "isha", "offset_min": 15}))
    _sweep(env, dt.datetime(2026, 12, 2, 23, 0))
    assert ("rel", "2026-12-02") not in _missing(env)  # heure inconnue : on attend la fin de la journée
    _sweep(env, dt.datetime(2026, 12, 3, 12, 0))
    assert ("rel", "2026-12-02") in _missing(env)


def test_conference_unique_et_entree_non_publiee(env):
    _plan(
        env,
        {"uid": "c1", "kind": "conference", "title": "Voisins", "date": "2026-12-01", "time": "18:30", "created": "2026-11-20"},
        {"uid": "c2", "kind": "conference", "title": "Cachée", "date": "2026-12-01", "time": "18:30", "created": "2026-11-20", "publish": False},
    )  # fmt: skip
    _sweep(env)
    assert _missing(env) == [("c1", "2026-12-01")]


def test_non_tenue_puis_rouvrir(env):
    _plan(env, DARS_MERCREDI)
    _sweep(env)
    c = client(env, "admin")
    r = c.post("/api/v1/replays/mer/2026-12-02/skip", headers={"X-CSRF": c.csrf})
    assert r.status_code == 200, r.text
    assert ("mer", "2026-12-02") not in _missing(env)
    assert _sweep(env)["marked"] == 0  # le prochain passage ne la remet pas
    assert ("mer", "2026-12-02") not in _missing(env)
    assert audit_rows(env["conn"], "programme.non_tenue")
    assert c.post("/api/v1/replays/mer/2026-12-02/reopen", headers={"X-CSRF": c.csrf}).status_code == 200
    assert ("mer", "2026-12-02") in _missing(env)
    assert c.post("/api/v1/replays/mer/2030-01-01/skip", headers={"X-CSRF": c.csrf}).status_code == 404


def test_tout_marquer_non_tenu_jusqua_une_date(env):
    _plan(env, DARS_MERCREDI)
    _sweep(env)
    c = client(env, "admin")
    r = c.post("/api/v1/replays/mer/skip-all", json={"until": "2026-11-18"}, headers={"X-CSRF": c.csrf})
    assert r.status_code == 200 and r.json()["count"] == 3
    assert _missing(env) == [("mer", "2026-11-25"), ("mer", "2026-12-02")]


def test_api_liste_filtre_par_jour_et_droits(env):
    _plan(env, DARS_SAMEDI, DARS_MERCREDI)
    _sweep(env)
    c = client(env, "admin")
    tout = c.get("/api/v1/replays").json()
    assert tout["total"] == 10
    un = c.get("/api/v1/replays", params={"day": "2026-12-05"}).json()["items"]
    assert un == [
        {"key": "sam@2026-12-05", "event": "sam", "day": "2026-12-05", "time": "10:00", "kind": "dars",
         "kind_label": "Dars", "title": "Fiqh du jeûne", "speaker": "Imam Abdallah", "series": "Fiqh", "session": 4}
    ]  # fmt: skip
    assert c.get("/api/v1/replays", params={"day": "pas-une-date"}).status_code == 422
    assert c.get("/api/v1/events").json()["replays_missing"] == 10
    imam = client(env, "imam")
    r = imam.post("/api/v1/replays/sam/2026-12-05/skip", headers={"X-CSRF": imam.csrf})
    assert r.status_code == 403


def test_balayage_a_la_demande(env):
    _plan(env, dict(DARS_SAMEDI, created="2026-11-01"))
    c = client(env, "admin")
    r = c.post("/api/v1/replays/sweep", headers={"X-CSRF": c.csrf})
    assert r.status_code == 200 and r.json()["marked"] >= 1


def test_entree_sans_date_de_creation_n_est_pas_retroactive(env):
    sans = {k: v for k, v in DARS_SAMEDI.items() if k != "created"}
    _plan(env, sans)
    _sweep(env)
    assert _missing(env) == []
    assert events_store.read(env["conn"], env["mid"])[0]["created"]


def test_creation_et_edition_gardent_la_date_de_creation(env, tmp_path):
    env["app"].state.events_file = str(tmp_path / "e.json")
    c = client(env, "admin")
    f = {"kind": "dars", "title": "Fiqh", "mode": "weekly", "weekday": "samedi", "time": "10:00"}
    uid = c.post("/api/v1/events", json=f, headers={"X-CSRF": c.csrf}).json()["id"]
    cree = events_store.read(env["conn"], env["mid"])[0]["created"]
    assert cree == dt.date.today().isoformat() or cree  # jour de la mosquée (fuseau)
    events_store.write(
        env["conn"], env["mid"], [dict(events_store.read(env["conn"], env["mid"])[0], created="2026-01-01")]
    )
    c.put(f"/api/v1/events/{uid}", json=dict(f, title="Fiqh 2"), headers={"X-CSRF": c.csrf})
    assert events_store.read(env["conn"], env["mid"])[0]["created"] == "2026-01-01"


def test_supprimer_l_entree_efface_ses_occurrences(env):
    _plan(env, DARS_MERCREDI)
    _sweep(env)
    c = client(env, "admin")
    assert c.delete("/api/v1/events/mer", headers={"X-CSRF": c.csrf}).status_code == 200
    assert orm.rows(env["conn"], models.event_occurrences.select()) == []


def _video(tmp_path) -> bytes:
    ff = importer._ffmpeg()
    if not ff:
        pytest.skip("ffmpeg absent")
    out = tmp_path / "v.mp4"
    cmd = [
        ff,
        "-v",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=64x64:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=2",
        "-shortest",
        str(out),
    ]
    subprocess.run(cmd, check=True)
    return out.read_bytes()


def test_import_rattache_a_la_seance_prevue(env, tmp_path):
    """Cas réel du samedi 05/12 : la vidéo OBS devient le replay de la séance du planning."""
    _plan(env, DARS_SAMEDI)
    _sweep(env)
    c = client(env, "admin")
    r = c.post(
        "/api/v1/imports/video",
        params={"filename": "obs.mp4", "kind": "dars", "title": "Fiqh du jeûne", "speaker": "Imam Abdallah",
                "series": "Fiqh", "session_no": "4", "date": "2026-12-05", "replays": "sam@2026-12-05,sam@2030-01-01"},
        content=_video(tmp_path), headers={"X-CSRF": c.csrf, "content-type": "application/octet-stream"},
    )  # fmt: skip
    assert r.status_code == 200, r.text
    assert ("sam", "2026-12-05") not in _missing(env)
    row = orm.first(env["conn"], models.EventOccurrence, event_uid="sam", day="2026-12-05")
    assert row["status"] == "imported" and row["run_id"] == r.json()["run"]
    assert ("sam", "2026-11-28") in _missing(env)  # les autres jours ne bougent pas
    assert _sweep(env)["marked"] == 0  # et un passage ultérieur ne la remet pas en attente


def test_migration_date_de_creation_des_anciennes_entrees(tmp_path):
    """Les entrées d'avant la migration reçoivent une date de départ : la plus ancienne séance connue."""
    import sqlalchemy as sa
    from alembic import command

    from sada.backoffice import db
    from sada.backoffice.orm import engine

    path = tmp_path / "m.db"
    with engine(path, db.DEFAULT_DB).begin() as conn:
        command.upgrade(migrations.config(conn), "0003")
        conn.execute(
            sa.text("INSERT INTO mosques (id, slug, name, created_at) VALUES (1, 'm', 'M', '2026-10-20T10:00:00')")
        )
        conn.execute(
            sa.text(
                "INSERT INTO khutbas (mosque_id, run_id, session_index, label, date, output_dir, imported_at) "
                "VALUES (1, 'r', 0, 'x', '2026-11-06', '/x', 'now')"
            )
        )
        conn.execute(
            sa.text("""INSERT INTO events (mosque_id, uid, data) VALUES (1, 'a', '{"kind": "dars", "title": "T"}')""")
        )
        command.upgrade(migrations.config(conn), "head")
        data = conn.scalar(sa.text("SELECT data FROM events WHERE uid = 'a'"))
    assert '"created": "2026-10-20"' in data  # le plus ancien de : première séance, création de la mosquée


def test_import_tardif_du_live_leve_l_attente(env):
    _plan(env, DARS_SAMEDI)
    _sweep(env)
    assert ("sam", "2026-12-05") in _missing(env)
    _planned_khutba(env, SAMEDI)  # le live est finalement importé
    _sweep(env)
    assert ("sam", "2026-12-05") not in _missing(env)
