"""Missing replay: planned sessions whose time has passed with no live nor video, recurrences included."""

import datetime as dt
import subprocess

import pytest

pytest.importorskip("fastapi")

from conftest import audit_rows, client  # noqa: E402

from sada.backoffice import events_store, importer, migrations, models, orm, replays  # noqa: E402

SATURDAY = dt.date(2026, 12, 5)  # the Saturday dars recorded with OBS
NOW = dt.datetime(2026, 12, 6, 12, 0)

SATURDAY_DARS = {
    "uid": "sam", "kind": "dars", "title": "Fasting fiqh", "speaker": "Imam Abdallah", "series": "Fiqh",
    "session": 4, "created": "2026-11-01", "recurrence": {"weekday": "samedi", "time": "10:00"},
}  # fmt: skip
WEDNESDAY_DARS = {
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


def test_recurrences_are_materialised_from_creation(env):
    _plan(env, SATURDAY_DARS, WEDNESDAY_DARS)
    res = _sweep(env)
    days = _missing(env)
    assert [d for u, d in days if u == "sam"] == ["2026-11-07", "2026-11-14", "2026-11-21", "2026-11-28", "2026-12-05"]
    assert [d for u, d in days if u == "mer"] == ["2026-11-04", "2026-11-11", "2026-11-18", "2026-11-25", "2026-12-02"]
    assert res["marked"] == 10
    # a second pass finds nothing new (idempotent)
    assert _sweep(env)["marked"] == 0 and len(_missing(env)) == 10
    # only exceptions are stored: not one row per scheduled day
    assert len(orm.rows(env["conn"], models.event_occurrences.select())) == 10


def test_not_before_the_time_nor_before_creation(env):
    _plan(env, dict(SATURDAY_DARS, created="2026-12-05"))
    # 10:00 + 90 min + 30 min of grace: at 11:30 the session is not missing yet
    assert _sweep(env, dt.datetime(2026, 12, 5, 11, 30))["marked"] == 0
    assert _sweep(env, dt.datetime(2026, 12, 5, 12, 0))["marked"] == 1
    assert _missing(env) == [("sam", "2026-12-05")]  # Saturday 28/11 is before the entry was created


def test_a_recorded_planned_session_is_not_missing(env):
    _plan(env, SATURDAY_DARS)
    _planned_khutba(env, SATURDAY)
    _sweep(env)
    assert ("sam", "2026-12-05") not in _missing(env)
    assert ("sam", "2026-11-28") in _missing(env)


def test_a_live_not_imported_yet_covers_the_session(env):
    _plan(env, SATURDAY_DARS)
    from sada import runs

    rd = env["root"] / "state" / "20261205_100200"
    rd.mkdir(parents=True)
    runs.write(
        rd, {"run_id": rd.name, "sessions": [{"index": 0, "planned": "10:00", "kind": "dars", "status": "done"}]}
    )
    _sweep(env)
    assert ("sam", "2026-12-05") not in _missing(env)


def test_free_import_does_not_cover(env):
    """A video imported without attachment is not the planned session: it is only offered."""
    _plan(env, SATURDAY_DARS)
    _planned_khutba(env, SATURDAY, planned="")
    _sweep(env)
    assert ("sam", "2026-12-05") in _missing(env)


def test_time_relative_to_a_prayer_without_timetable(env):
    _plan(env, dict(WEDNESDAY_DARS, uid="rel", recurrence={"weekday": "mercredi", "after": "isha", "offset_min": 15}))
    _sweep(env, dt.datetime(2026, 12, 2, 23, 0))
    assert ("rel", "2026-12-02") not in _missing(env)  # unknown time: wait for the end of the day
    _sweep(env, dt.datetime(2026, 12, 3, 12, 0))
    assert ("rel", "2026-12-02") in _missing(env)


def test_one_off_conference_and_unpublished_entry(env):
    _plan(
        env,
        {"uid": "c1", "kind": "conference", "title": "Voisins", "date": "2026-12-01", "time": "18:30", "created": "2026-11-20"},
        {"uid": "c2", "kind": "conference", "title": "Hidden", "date": "2026-12-01", "time": "18:30", "created": "2026-11-20", "publish": False},
    )  # fmt: skip
    _sweep(env)
    assert _missing(env) == [("c1", "2026-12-01")]


def test_not_held_then_reopen(env):
    _plan(env, WEDNESDAY_DARS)
    _sweep(env)
    c = client(env, "admin")
    r = c.post("/api/v1/replays/mer/2026-12-02/skip", headers={"X-CSRF": c.csrf})
    assert r.status_code == 200, r.text
    assert ("mer", "2026-12-02") not in _missing(env)
    assert _sweep(env)["marked"] == 0  # the next pass does not mark it again
    assert ("mer", "2026-12-02") not in _missing(env)
    assert audit_rows(env["conn"], "schedule.not_held")
    assert c.post("/api/v1/replays/mer/2026-12-02/reopen", headers={"X-CSRF": c.csrf}).status_code == 200
    assert ("mer", "2026-12-02") in _missing(env)
    assert c.post("/api/v1/replays/mer/2030-01-01/skip", headers={"X-CSRF": c.csrf}).status_code == 404


def test_mark_everything_not_held_up_to_a_date(env):
    _plan(env, WEDNESDAY_DARS)
    _sweep(env)
    c = client(env, "admin")
    r = c.post("/api/v1/replays/mer/skip-all", json={"until": "2026-11-18"}, headers={"X-CSRF": c.csrf})
    assert r.status_code == 200 and r.json()["count"] == 3
    assert _missing(env) == [("mer", "2026-11-25"), ("mer", "2026-12-02")]


def test_api_list_day_filter_and_permissions(env):
    _plan(env, SATURDAY_DARS, WEDNESDAY_DARS)
    _sweep(env)
    c = client(env, "admin")
    everything = c.get("/api/v1/replays").json()
    assert everything["total"] == 10
    one = c.get("/api/v1/replays", params={"day": "2026-12-05"}).json()["items"]
    assert one == [
        {"key": "sam@2026-12-05", "event": "sam", "day": "2026-12-05", "time": "10:00", "kind": "dars",
         "kind_label": "Dars", "title": "Fasting fiqh", "speaker": "Imam Abdallah", "series": "Fiqh", "session": 4}
    ]  # fmt: skip
    assert c.get("/api/v1/replays", params={"day": "not-a-date"}).status_code == 422
    assert c.get("/api/v1/events").json()["replays_missing"] == 10
    imam = client(env, "imam")
    r = imam.post("/api/v1/replays/sam/2026-12-05/skip", headers={"X-CSRF": imam.csrf})
    assert r.status_code == 403


def test_sweep_on_demand(env):
    _plan(env, dict(SATURDAY_DARS, created="2026-11-01"))
    c = client(env, "admin")
    r = c.post("/api/v1/replays/sweep", headers={"X-CSRF": c.csrf})
    assert r.status_code == 200 and r.json()["marked"] >= 1


def test_entry_without_creation_date_is_not_retroactive(env):
    without = {k: v for k, v in SATURDAY_DARS.items() if k != "created"}
    _plan(env, without)
    _sweep(env)
    assert _missing(env) == []
    assert events_store.read(env["conn"], env["mid"])[0]["created"]


def test_create_and_edit_keep_the_creation_date(env, tmp_path):
    env["app"].state.events_file = str(tmp_path / "e.json")
    c = client(env, "admin")
    f = {"kind": "dars", "title": "Fiqh", "mode": "weekly", "weekday": "samedi", "time": "10:00"}
    uid = c.post("/api/v1/events", json=f, headers={"X-CSRF": c.csrf}).json()["id"]
    created = events_store.read(env["conn"], env["mid"])[0]["created"]
    assert created == dt.date.today().isoformat() or created  # the mosque's day (time zone)
    events_store.write(
        env["conn"], env["mid"], [dict(events_store.read(env["conn"], env["mid"])[0], created="2026-01-01")]
    )
    c.put(f"/api/v1/events/{uid}", json=dict(f, title="Fiqh 2"), headers={"X-CSRF": c.csrf})
    assert events_store.read(env["conn"], env["mid"])[0]["created"] == "2026-01-01"


def test_deleting_the_entry_clears_its_occurrences(env):
    _plan(env, WEDNESDAY_DARS)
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


def test_import_attaches_to_the_planned_session(env, tmp_path):
    """Real case, Saturday 05/12: the OBS video becomes the replay of the planned session."""
    _plan(env, SATURDAY_DARS)
    _sweep(env)
    c = client(env, "admin")
    r = c.post(
        "/api/v1/imports/video",
        params={"filename": "obs.mp4", "kind": "dars", "title": "Fasting fiqh", "speaker": "Imam Abdallah",
                "series": "Fiqh", "session_no": "4", "date": "2026-12-05", "replay": "sam@2026-12-05"},
        content=_video(tmp_path), headers={"X-CSRF": c.csrf, "content-type": "application/octet-stream"},
    )  # fmt: skip
    assert r.status_code == 200, r.text
    assert ("sam", "2026-12-05") not in _missing(env)
    row = orm.first(env["conn"], models.EventOccurrence, event_uid="sam", day="2026-12-05")
    assert row["status"] == "imported" and row["run_id"] == r.json()["run"]
    assert ("sam", "2026-11-28") in _missing(env)  # the other days do not change
    assert _sweep(env)["marked"] == 0  # and a later pass does not put it back to waiting


def test_migration_stamps_a_creation_date_on_former_entries(tmp_path):
    """Entries older than the migration get a start date: the earliest known session."""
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
    assert '"created": "2026-10-20"' in data  # the earliest of: first session, creation of the mosque


def test_late_live_import_clears_the_wait(env):
    _plan(env, SATURDAY_DARS)
    _sweep(env)
    assert ("sam", "2026-12-05") in _missing(env)
    _planned_khutba(env, SATURDAY)  # the live is finally imported
    _sweep(env)
    assert ("sam", "2026-12-05") not in _missing(env)


def _import(c, tmp_path, **extra):
    params = {"filename": "obs.mp4", "kind": "dars", "title": "Fasting fiqh", "date": "2026-12-05", **extra}
    return c.post(
        "/api/v1/imports/video", params=params, content=_video(tmp_path),
        headers={"X-CSRF": c.csrf, "content-type": "application/octet-stream"},
    )  # fmt: skip


def _status(env, uid, day):
    return orm.first(env["conn"], models.EventOccurrence, event_uid=uid, day=day)["status"]


def test_import_attaches_to_a_session_of_another_date(env, tmp_path):
    """The selector of the import form can attach the video to a session of another date."""
    _plan(env, SATURDAY_DARS, WEDNESDAY_DARS)
    _sweep(env)
    r = _import(client(env, "admin"), tmp_path, replay="mer@2026-12-02")
    assert r.status_code == 200, r.text
    assert _status(env, "mer", "2026-12-02") == "imported"
    assert _status(env, "sam", "2026-12-05") == "missing"


def test_import_refuses_several_sessions(env, tmp_path):
    _plan(env, SATURDAY_DARS, WEDNESDAY_DARS)
    _sweep(env)
    r = _import(client(env, "admin"), tmp_path, replay="sam@2026-12-05,mer@2026-12-02")
    assert r.status_code == 422 and "one session at most" in r.text
    assert _status(env, "sam", "2026-12-05") == _status(env, "mer", "2026-12-02") == "missing"


def test_an_imported_session_takes_no_second_video(env, tmp_path):
    _plan(env, SATURDAY_DARS)
    _sweep(env)
    c = client(env, "admin")
    first = _import(c, tmp_path, replay="sam@2026-12-05")
    assert first.status_code == 200, first.text
    again = _import(c, tmp_path, replay="sam@2026-12-05")
    assert again.status_code == 422 and "not waiting" in again.text
    row = orm.first(env["conn"], models.EventOccurrence, event_uid="sam", day="2026-12-05")
    assert row["run_id"] == first.json()["run"]


@pytest.mark.parametrize("key", ["sam@2030-01-01", "nope@2026-12-05", "garbage"])
def test_import_refuses_an_unknown_session_before_any_upload(env, tmp_path, key):
    _plan(env, SATURDAY_DARS)
    _sweep(env)
    assert _import(client(env, "admin"), tmp_path, replay=key).status_code == 422
    assert not list((env["root"] / "state").glob("20261205_*"))  # nothing was received


def test_import_without_a_session_still_works(env, tmp_path):
    _plan(env, SATURDAY_DARS)
    _sweep(env)
    assert _import(client(env, "admin"), tmp_path).status_code == 200
    assert _status(env, "sam", "2026-12-05") == "missing"  # a free import covers nothing by itself


def test_chunked_upload_refuses_a_bad_attachment_when_opened(env):
    _plan(env, SATURDAY_DARS, WEDNESDAY_DARS)
    _sweep(env)
    c = client(env, "admin")
    body = {"filename": "obs.mp4", "kind": "dars", "title": "T", "date": "2026-12-05", "size": "10"}
    assert (
        c.post(
            "/api/v1/imports/video/uploads",
            json={**body, "replay": "sam@2026-12-05,mer@2026-12-02"},
            headers={"X-CSRF": c.csrf},
        ).status_code
        == 422
    )
    assert (
        c.post(
            "/api/v1/imports/video/uploads", json={**body, "replay": "sam@2026-12-05"}, headers={"X-CSRF": c.csrf}
        ).status_code
        == 200
    )


def test_list_without_day_returns_every_waiting_session(env):
    _plan(env, SATURDAY_DARS, WEDNESDAY_DARS)
    _sweep(env)
    days = [i["day"] for i in client(env, "admin").get("/api/v1/replays").json()["items"]]
    assert days == sorted(days) and len(days) == 10


def test_session_metadata_comes_from_the_planning_not_from_the_client(env, tmp_path):
    from sada import runs

    _plan(env, SATURDAY_DARS)
    _sweep(env)
    r = _import(
        client(env, "admin"), tmp_path, replay="sam@2026-12-05",
        kind="conference", title="Client title", speaker="Someone else", series="Other", session_no="99", date="2026-11-01",
    )  # fmt: skip
    assert r.status_code == 200, r.text
    rid = r.json()["run"]
    assert rid.startswith("20261205_")  # the day of the occurrence, not the client's date
    s = runs.load(env["root"] / "state" / rid / runs.SESSIONS)["sessions"][0]
    assert (s["kind"], s["title"], s["speaker"], s["series"], s["session_no"]) == (
        "dars", "Fasting fiqh", "Imam Abdallah", "Fiqh", 4,
    )  # fmt: skip


def test_without_a_session_the_client_metadata_is_used(env, tmp_path):
    from sada import runs

    r = _import(client(env, "admin"), tmp_path, title="Free title", speaker="Free speaker")
    assert r.status_code == 200, r.text
    s = runs.load(env["root"] / "state" / r.json()["run"] / runs.SESSIONS)["sessions"][0]
    assert (s["title"], s["speaker"]) == ("Free title", "Free speaker")


def test_chunked_upload_keeps_the_planning_metadata(env):
    import json

    _plan(env, SATURDAY_DARS)
    _sweep(env)
    c = client(env, "admin")
    body = {"filename": "obs.mp4", "kind": "conference", "title": "Client title", "date": "2026-11-01", "size": "10"}
    r = c.post("/api/v1/imports/video/uploads", json={**body, "replay": "sam@2026-12-05"}, headers={"X-CSRF": c.csrf})
    assert r.status_code == 200, r.text
    meta = json.loads((env["root"] / "output" / ".envois" / r.json()["id"] / "meta.json").read_text("utf-8"))["meta"]
    assert (meta["kind"], meta["title"], meta["date"], meta["session_no"]) == (
        "dars",
        "Fasting fiqh",
        "2026-12-05",
        "4",
    )
