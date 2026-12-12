"""Missing replay: planned sessions whose time has passed with no live nor video, recurrences included."""

import datetime as dt
import subprocess

import pytest

pytest.importorskip("fastapi")

from conftest import audit_rows, client, one  # noqa: E402

from sada.backoffice import db, events_store, migrations, models, orm, replays, traitement  # noqa: E402
from sada.pipeline import binaries  # noqa: E402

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


REL_DARS = dict(WEDNESDAY_DARS, uid="rel", recurrence={"weekday": "mercredi", "after": "isha", "offset_min": 15})


def test_time_relative_to_a_prayer_without_timetable_is_not_marked(env):
    """No prayer times for the day: the start is unknown, so nothing is marked (and nothing guessed)."""
    _plan(env, REL_DARS)
    _sweep(env, dt.datetime(2026, 12, 20, 12, 0))
    assert [m for m in _missing(env) if m[0] == "rel"] == []


def test_time_relative_to_a_prayer_uses_the_day_timetable(env, monkeypatch):
    _plan(env, REL_DARS)
    monkeypatch.setattr(
        replays.prayer_times,
        "effective_days",
        lambda conn, mosque, a, b: iter([(dt.date(2026, 12, 2), {"isha": "19:30"})]),
    )
    # isha 19:30 + 15 min + 90 min + 30 min of grace = 21:45
    _sweep(env, dt.datetime(2026, 12, 2, 21, 30))
    assert _missing(env) == []
    _sweep(env, dt.datetime(2026, 12, 2, 21, 50))
    assert _missing(env) == [("rel", "2026-12-02")]


def test_unreadable_prayer_times_mark_nothing_and_keep_existing_rows(env, monkeypatch, caplog):
    _plan(env, REL_DARS)
    replays._insert_ignore(
        env["conn"], mosque_id=env["mid"], event_uid="rel", day="2026-12-02", status="missing", run_id="",
        created_at="x", updated_at="x",
    )  # fmt: skip
    orm.done(env["conn"])

    def boom(*a):
        raise RuntimeError("timetable down")

    monkeypatch.setattr(replays.prayer_times, "effective_days", boom)
    res = _sweep(env, dt.datetime(2026, 12, 20, 12, 0))
    assert res["marked"] == 0 and res["removed"] == 0
    assert _missing(env) == [("rel", "2026-12-02")]  # undetermined, so not treated as an orphan
    assert "prayer times unreadable" in caplog.text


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
         "kind_label": "Dars", "title": "Fasting fiqh", "speaker": "Imam Abdallah", "series": "Fiqh", "session": 8}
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


def test_entry_without_creation_stamp_is_ignored_and_never_written(env):
    """The sweep does not rewrite the schedule (it could overwrite a concurrent edit): no stamp, no retroactivity."""
    without = {k: v for k, v in SATURDAY_DARS.items() if k != "created"}
    _plan(env, without)
    before = events_store.read(env["conn"], env["mid"])
    _sweep(env)
    assert _missing(env) == []
    assert events_store.read(env["conn"], env["mid"]) == before


def test_create_stamps_the_mosque_local_time_and_edit_keeps_it_unless_the_days_change(env, tmp_path):
    from zoneinfo import ZoneInfo

    from conftest import set_mosque

    set_mosque(env["conn"], env["mid"], timezone="Pacific/Kiritimati")  # UTC+14: far from the machine's zone
    env["app"].state.events_file = str(tmp_path / "e.json")
    c = client(env, "admin")
    f = {"kind": "dars", "title": "Fiqh", "mode": "weekly", "weekday": "samedi", "time": "10:00"}
    uid = c.post("/api/v1/events", json=f, headers={"X-CSRF": c.csrf}).json()["id"]
    created = events_store.read(env["conn"], env["mid"])[0]["created"]
    local = dt.datetime.now(ZoneInfo("Pacific/Kiritimati")).replace(tzinfo=None)
    assert abs((dt.datetime.fromisoformat(created) - local).total_seconds()) < 120
    stored = events_store.read(env["conn"], env["mid"])[0]
    events_store.write(env["conn"], env["mid"], [dict(stored, created="2026-01-01T08:00:00")])
    assert c.put(f"/api/v1/events/{uid}", json=dict(f, title="Fiqh 2"), headers={"X-CSRF": c.csrf}).status_code == 200
    assert events_store.read(env["conn"], env["mid"])[0]["created"] == "2026-01-01T08:00:00"  # title only
    r = c.put(f"/api/v1/events/{uid}", json=dict(f, weekday="dimanche"), headers={"X-CSRF": c.csrf})
    assert r.status_code == 200
    restamped = events_store.read(env["conn"], env["mid"])[0]["created"]
    assert abs((dt.datetime.fromisoformat(restamped) - local).total_seconds()) < 120  # the days changed


def test_deleting_the_entry_clears_its_occurrences(env):
    _plan(env, WEDNESDAY_DARS)
    _sweep(env)
    c = client(env, "admin")
    assert c.delete("/api/v1/events/mer", headers={"X-CSRF": c.csrf}).status_code == 200
    assert orm.rows(env["conn"], models.event_occurrences.select()) == []


def _video(tmp_path) -> bytes:
    ff = binaries.find_ffmpeg()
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


def test_migration_starts_each_entry_the_day_its_mosque_went_live(tmp_path):
    """First recorded khutba or run, else the mosque's creation day (in its time zone): no fixed look-back."""
    import sqlalchemy as sa
    from alembic import command

    from sada.backoffice import db
    from sada.backoffice.orm import engine

    runs_dir = tmp_path / "state"
    (runs_dir / "20261001_100000").mkdir(parents=True)
    path = tmp_path / "m.db"
    with engine(path, db.DEFAULT_DB).begin() as conn:
        command.upgrade(migrations.config(conn), "0003")
        for mid, tz, made, state in (
            (1, "Europe/Paris", "2026-10-20T10:00:00+00:00", ""),  # has a khutba on 2026-11-06
            (2, "Pacific/Auckland", "2026-10-20T20:00:00+00:00", ""),  # nothing yet: created, local day = 21st
            (3, "Europe/Paris", "2026-10-20T10:00:00+00:00", str(runs_dir)),  # an earlier run on disk
            (4, "Not/AZone", "2026-10-20T10:00:00", ""),  # unknown zone: still stamped
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO mosques (id, slug, name, created_at, timezone, state_dir) VALUES (:i, :s, 'M', :c, :t, :d)"
                ),
                {"i": mid, "s": f"m{mid}", "c": made, "t": tz, "d": state},
            )
            conn.execute(
                sa.text("INSERT INTO events (mosque_id, uid, data) VALUES (:i, 'a', :d)"),
                {"i": mid, "d": '{"kind": "dars", "title": "T"}'},
            )
        conn.execute(
            sa.text(
                "INSERT INTO khutbas (mosque_id, run_id, session_index, label, date, output_dir, imported_at) "
                "VALUES (1, 'r', 0, 'x', '2026-11-06', '/x', 'now')"
            )
        )
        conn.execute(
            sa.text(
                """INSERT INTO events (mosque_id, uid, data) VALUES (1, 'kept', '{"kind": "dars", "title": "K", "created": "2026-11-30T09:00:00"}')"""
            )
        )
        command.upgrade(migrations.config(conn), "head")
        got = dict(conn.execute(sa.text("SELECT mosque_id || uid, data FROM events")).all())
    import json

    stamp = lambda k: json.loads(got[k])["created"]  # noqa: E731
    assert stamp("1a") == "2026-11-06T00:00:00"
    assert stamp("2a") == "2026-10-21T00:00:00"
    assert stamp("3a") == "2026-10-01T00:00:00"
    assert stamp("4a") == "2026-10-20T00:00:00"
    assert stamp("1kept") == "2026-11-30T09:00:00"  # an existing stamp is never touched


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
        "dars", "Fasting fiqh", "Imam Abdallah", "Fiqh", 8,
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
        "8",
    )


# ------------------------------------------------------------------ review round: sweep, transitions, races


def test_creation_timestamp_a_session_entered_after_its_slot_is_not_missing(env):
    _plan(env, dict(SATURDAY_DARS, created="2026-12-05T11:00:00"))  # entered at 11:00, the slot was 10:00
    _sweep(env)
    assert _missing(env) == []
    _plan(env, dict(SATURDAY_DARS, created="2026-12-05T09:00:00"))
    _sweep(env)
    assert _missing(env) == [("sam", "2026-12-05")]


def test_periodic_pass_looks_back_a_few_days_only_the_full_pass_goes_to_the_creation(env):
    _plan(env, dict(SATURDAY_DARS, created="2026-10-01"))
    res = replays.sweep(env["conn"], _mosque(env), NOW, full=False)
    assert res["marked"] == 1 and _missing(env) == [("sam", "2026-12-05")]
    res = replays.sweep(env["conn"], _mosque(env), NOW, full=True)
    assert res["marked"] == 9  # every Saturday since 10 October that is not marked yet


def test_a_pass_that_changes_nothing_commits_nothing(env, monkeypatch):
    _plan(env, SATURDAY_DARS)
    _sweep(env)
    commits = []
    monkeypatch.setattr(replays.orm, "done", lambda conn: commits.append(1))
    assert _sweep(env)["marked"] == 0
    assert commits == []


def test_dry_run_counts_and_writes_nothing(env):
    _plan(env, SATURDAY_DARS, WEDNESDAY_DARS)
    res = replays.sweep(env["conn"], _mosque(env), NOW, dry_run=True)
    assert res["marked"] == 10 and _missing(env) == []


def test_command_line_dry_run_prints_a_count_per_mosque_then_the_real_run_writes(env, capsys):
    from conftest import set_mosque

    from sada.backoffice import __main__ as cli

    _plan(env, SATURDAY_DARS)
    other = db.create_mosque(env["conn"], "other-mosque", "Other", state_dir=str(env["root"] / "state2"))
    orm.done(env["conn"])
    assert cli.main(["--db", str(env["path"]), "replays", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "ma-mosquee" in out and "other-mosque" in out and "would be waiting" in out
    assert _missing(env) == []
    cli.main(["--db", str(env["path"]), "replays", "--mosque", "ma-mosquee"])
    assert "now waiting" in capsys.readouterr().out
    assert _missing(env) and replays.pending(env["conn"], {"id": other}) == []
    set_mosque(env["conn"], env["mid"], timezone="Not/AZone")
    cli.main(["--db", str(env["path"]), "replays", "--mosque", "ma-mosquee"])
    assert "not checked" in capsys.readouterr().out


def test_invalid_time_zone_marks_nothing_and_says_so(env, caplog):
    from conftest import set_mosque

    _plan(env, SATURDAY_DARS)
    set_mosque(env["conn"], env["mid"], timezone="Not/AZone")
    res = replays.sweep(env["conn"], _mosque(env))
    assert "invalid time zone" in res["error"] and res["marked"] == 0
    assert "invalid time zone" in caplog.text and _missing(env) == []
    c = client(env, "admin")
    assert c.post("/api/v1/replays/sweep", headers={"X-CSRF": c.csrf}).status_code == 422


def test_local_now_follows_the_mosque_time_zone(env):
    from conftest import set_mosque

    set_mosque(env["conn"], env["mid"], timezone="Pacific/Kiritimati")
    east = replays.local_now(_mosque(env))
    set_mosque(env["conn"], env["mid"], timezone="Pacific/Pago_Pago")
    west = replays.local_now(_mosque(env))
    assert 24.5 < (east - west).total_seconds() / 3600 < 25.5  # UTC+14 against UTC-11


def test_orphan_rows_are_removed_but_a_live_import_or_a_skip_is_kept(env):
    _plan(env, WEDNESDAY_DARS)
    _sweep(env)
    for uid, day, status in (("ghost", "2026-12-02", "missing"), ("mer", "2026-12-02", "missing")):
        replays._insert_ignore(
            env["conn"],
            mosque_id=env["mid"],
            event_uid=uid,
            day=day,
            status=status,
            run_id="",
            created_at="x",
            updated_at="x",
        )
    orm.done(env["conn"])
    replays.transition(env["conn"], env["mid"], "mer", "2026-11-25", "missing", "skipped")
    _plan(env, dict(WEDNESDAY_DARS, recurrence={"weekday": "jeudi", "time": "20:00"}, created="2026-12-04T00:00:00"))
    res = _sweep(env)
    assert res["removed"] >= 3  # the ghost entry, and the Wednesdays the entry no longer produces
    assert _missing(env) == []
    assert _status(env, "mer", "2026-11-25") == "skipped"  # a decision of the user stays


def test_changing_the_days_of_an_entry_drops_its_waiting_sessions_at_once(env, tmp_path):
    env["app"].state.events_file = str(tmp_path / "e.json")
    c = client(env, "admin")
    f = {"kind": "dars", "title": "Fiqh", "mode": "weekly", "weekday": "samedi", "time": "10:00"}
    uid = c.post("/api/v1/events", json=f, headers={"X-CSRF": c.csrf}).json()["id"]
    replays._insert_ignore(
        env["conn"],
        mosque_id=env["mid"],
        event_uid=uid,
        day="2026-11-28",
        status="missing",
        run_id="",
        created_at="x",
        updated_at="x",
    )
    replays._insert_ignore(
        env["conn"],
        mosque_id=env["mid"],
        event_uid=uid,
        day="2026-11-21",
        status="skipped",
        run_id="",
        created_at="x",
        updated_at="x",
    )
    orm.done(env["conn"])
    c.put(f"/api/v1/events/{uid}", json=dict(f, weekday="dimanche"), headers={"X-CSRF": c.csrf})
    assert (
        _status(env, uid, "2026-11-21") == "skipped"
        and orm.first(env["conn"], models.EventOccurrence, event_uid=uid, day="2026-11-28") is None
    )


def test_transitions_only_follow_missing_to_skipped_and_skipped_to_missing(env):
    _plan(env, WEDNESDAY_DARS)
    _sweep(env)
    c = client(env, "admin")
    post = lambda action, day="2026-12-02": c.post(f"/api/v1/replays/mer/{day}/{action}", headers={"X-CSRF": c.csrf})  # noqa: E731
    assert post("reopen").status_code == 409  # missing cannot be reopened
    assert post("skip").status_code == 200
    assert post("skip").status_code == 409  # already skipped
    assert not audit_rows(env["conn"], "schedule.replay_expected")
    assert len(audit_rows(env["conn"], "schedule.not_held")) == 1  # the refused one wrote no audit
    assert post("reopen").status_code == 200
    assert post("skip", "2030-01-01").status_code == 404


def test_an_imported_session_can_neither_be_skipped_nor_reopened(env):
    _plan(env, SATURDAY_DARS)
    _sweep(env)
    assert replays.reserve(env["conn"], env["mid"], "sam@2026-12-05") and replays.confirm(
        env["conn"], env["mid"], "sam@2026-12-05", "r1"
    )
    c = client(env, "admin")
    for action in ("skip", "reopen"):
        assert c.post(f"/api/v1/replays/sam/2026-12-05/{action}", headers={"X-CSRF": c.csrf}).status_code == 409
    assert _status(env, "sam", "2026-12-05") == "imported"


def test_skip_all_counts_what_moved_and_audits_only_a_change(env):
    _plan(env, WEDNESDAY_DARS)
    _sweep(env)
    c = client(env, "admin")
    assert c.post("/api/v1/replays/mer/skip-all", json={}, headers={"X-CSRF": c.csrf}).json()["count"] == 5
    assert c.post("/api/v1/replays/mer/skip-all", json={}, headers={"X-CSRF": c.csrf}).json()["count"] == 0
    assert len(audit_rows(env["conn"], "schedule.not_held_many")) == 1


def test_reservation_is_atomic_only_one_of_two_takes_the_session(env):
    _plan(env, SATURDAY_DARS)
    _sweep(env)
    assert replays.reserve(env["conn"], env["mid"], "sam@2026-12-05") is True
    assert replays.reserve(env["conn"], env["mid"], "sam@2026-12-05") is False
    assert replays.confirm(env["conn"], env["mid"], "sam@2026-12-05", "r1") is True
    assert replays.confirm(env["conn"], env["mid"], "sam@2026-12-05", "r2") is False  # a second run never replaces it
    assert orm.first(env["conn"], models.EventOccurrence, event_uid="sam", day="2026-12-05")["run_id"] == "r1"


def test_a_lost_race_is_a_clear_409_and_no_second_video_is_received(env, tmp_path, monkeypatch):
    _plan(env, SATURDAY_DARS)
    _sweep(env)
    c = client(env, "admin")
    assert _import(c, tmp_path, replay="sam@2026-12-05").status_code == 200
    runs_before = sorted(p.name for p in (env["root"] / "state").glob("2026*"))
    # both requests passed the early check; only the conditional UPDATE decides
    monkeypatch.setattr(replays, "check_attachable", lambda conn, mid, value: value.strip())
    r = _import(c, tmp_path, replay="sam@2026-12-05")
    assert r.status_code == 409 and "another video" in r.text
    assert sorted(p.name for p in (env["root"] / "state").glob("2026*")) == runs_before


def test_a_failed_upload_gives_the_session_back(env, tmp_path):
    _plan(env, SATURDAY_DARS)
    _sweep(env)
    c = client(env, "admin")
    r = c.post(
        "/api/v1/imports/video",
        params={"filename": "x.exe", "kind": "dars", "date": "2026-12-05", "replay": "sam@2026-12-05"},
        content=b"nope", headers={"X-CSRF": c.csrf, "content-type": "application/octet-stream"},
    )  # fmt: skip
    assert r.status_code == 422
    assert _status(env, "sam", "2026-12-05") == "missing"
    assert _import(c, tmp_path, replay="sam@2026-12-05").status_code == 200  # and it can be taken again


def test_chunked_upload_runs_through_to_the_attachment(env, tmp_path):
    _plan(env, SATURDAY_DARS)
    _sweep(env)
    c = client(env, "admin")
    data = _video(tmp_path)
    body = {"filename": "obs.mp4", "kind": "dars", "title": "x", "date": "2026-12-05", "size": str(len(data))}
    opened = c.post(
        "/api/v1/imports/video/uploads", json={**body, "replay": "sam@2026-12-05"}, headers={"X-CSRF": c.csrf}
    )
    assert opened.status_code == 200, opened.text
    assert _status(env, "sam", "2026-12-05") == "missing"  # nothing is reserved while the bytes travel
    uid = opened.json()["id"]
    put = c.put(f"/api/v1/imports/video/uploads/{uid}", params={"offset": 0}, content=data,
                headers={"X-CSRF": c.csrf, "content-type": "application/octet-stream"})  # fmt: skip
    assert put.status_code == 200, put.text
    done = c.post(f"/api/v1/imports/video/uploads/{uid}/complete", headers={"X-CSRF": c.csrf})
    assert done.status_code == 200, done.text
    row = orm.first(env["conn"], models.EventOccurrence, event_uid="sam", day="2026-12-05")
    assert (row["status"], row["run_id"]) == ("imported", done.json()["run"])


def test_chunked_upload_that_lost_its_session_is_dropped_with_a_409(env, tmp_path):
    _plan(env, SATURDAY_DARS)
    _sweep(env)
    c = client(env, "admin")
    data = _video(tmp_path)
    body = {"filename": "obs.mp4", "kind": "dars", "title": "x", "date": "2026-12-05", "size": str(len(data))}
    uid = c.post(
        "/api/v1/imports/video/uploads", json={**body, "replay": "sam@2026-12-05"}, headers={"X-CSRF": c.csrf}
    ).json()["id"]
    c.put(
        f"/api/v1/imports/video/uploads/{uid}",
        params={"offset": 0},
        content=data,
        headers={"X-CSRF": c.csrf, "content-type": "application/octet-stream"},
    )
    assert (
        c.post("/api/v1/replays/sam/2026-12-05/skip", headers={"X-CSRF": c.csrf}).status_code == 200
    )  # cancelled meanwhile
    done = c.post(f"/api/v1/imports/video/uploads/{uid}/complete", headers={"X-CSRF": c.csrf})
    assert done.status_code == 422  # no longer waiting: refused before anything is created
    assert _status(env, "sam", "2026-12-05") == "skipped"


def test_a_lost_video_puts_the_session_back_to_waiting(env):

    _plan(env, SATURDAY_DARS)
    _sweep(env)
    state = env["root"] / "state"
    for day, run in (
        ("2026-12-05", "20261205_120000"),
        ("2026-11-28", "20261128_120000"),
        ("2026-11-21", "20261121_120000"),
    ):
        assert replays.reserve(env["conn"], env["mid"], f"sam@{day}") and replays.confirm(
            env["conn"], env["mid"], f"sam@{day}", run
        )
    mosque = one(env["conn"], models.Mosque, id=env["mid"])
    (state / "20261128_120000").mkdir(parents=True)  # processing failed
    traitement._maj(env["conn"], mosque, "20261128_120000", 0, etat="echec")
    (state / "20261121_120000").mkdir(parents=True)  # healthy: processing done
    traitement._maj(env["conn"], mosque, "20261121_120000", 0, etat="termine")
    # 2026-12-05's run directory was never created (deleted): lost as well
    res = _sweep(env)
    assert res["released"] == 2
    assert _status(env, "sam", "2026-12-05") == "missing" and _status(env, "sam", "2026-11-28") == "missing"
    assert _status(env, "sam", "2026-11-21") == "imported"


def test_a_dead_reservation_is_released_but_a_fresh_one_is_kept(env):
    from sqlalchemy import update

    _plan(env, SATURDAY_DARS)
    _sweep(env)
    for day in ("2026-12-05", "2026-11-28"):
        assert replays.reserve(env["conn"], env["mid"], f"sam@{day}")
    old = (dt.datetime.now(dt.UTC) - dt.timedelta(days=3)).isoformat(timespec="seconds")
    env["conn"].execute(
        update(models.EventOccurrence).where(models.EventOccurrence.day == "2026-11-28").values(updated_at=old)
    )
    orm.done(env["conn"])
    assert _sweep(env)["released"] == 1
    assert _status(env, "sam", "2026-11-28") == "missing" and _status(env, "sam", "2026-12-05") == "imported"


def test_another_mosque_is_never_touched(env):
    from sada.backoffice import db

    other = db.create_mosque(env["conn"], "other", "Other", state_dir=str(env["root"] / "state-other"))
    orm.done(env["conn"])
    events_store.write(env["conn"], other, [SATURDAY_DARS])
    _plan(env, SATURDAY_DARS)  # the same uid in both mosques
    mine, theirs = _mosque(env), orm.first(env["conn"], models.Mosque, id=other)
    replays.sweep(env["conn"], mine, NOW)
    assert replays.pending(env["conn"], theirs) == []  # sweeping one mosque writes nothing for the other
    replays.sweep(env["conn"], theirs, NOW)
    assert len(replays.pending(env["conn"], theirs)) == 5
    c = client(env, "admin")
    assert c.post("/api/v1/replays/sam/2026-12-05/skip", headers={"X-CSRF": c.csrf}).status_code == 200
    assert [p["day"] for p in replays.pending(env["conn"], theirs)][-1] == "2026-12-05"  # theirs still waits
    assert ("sam", "2026-12-05") not in _missing(env)
    assert replays.skip_many(env["conn"], other, "sam") == 5 and ("sam", "2026-11-28") in _missing(env)
    assert replays.reserve(env["conn"], other, "sam@2026-11-28") is False  # skipped there, and mine is untouched


def test_no_catch_up_for_an_entry_or_a_mosque_added_after_the_deployment(env, tmp_path):
    """Retroactivity is the migration's, once, for what already exists. An entry entered afterwards counts from its
    own `created` stamp only, even in a full pass; so does an entry of a mosque created afterwards, or one taken
    over from the former programme file."""

    env["app"].state.events_file = str(tmp_path / "legacy.json")
    c = client(env, "admin")
    f = {"kind": "dars", "title": "New class", "mode": "weekly", "weekday": "samedi", "time": "10:00"}
    uid = c.post("/api/v1/events", json=f, headers={"X-CSRF": c.csrf}).json()["id"]
    created = dt.datetime.fromisoformat(events_store.read(env["conn"], env["mid"])[0]["created"])
    later = created + dt.timedelta(days=15)  # two Saturdays after the entry was entered
    replays.sweep(env["conn"], _mosque(env), later, full=True)
    days = [d for u, d in _missing(env) if u == uid]
    assert days and all(dt.date.fromisoformat(d) >= created.date() for d in days)
    assert not [d for d in days if dt.datetime.fromisoformat(d + "T10:00:00") < created]  # nothing before the stamp
    assert len(days) <= 3

    # a mosque created after the deployment, with its own new entry: nothing before the entry either
    other = db.create_mosque(env["conn"], "late", "Late mosque", state_dir=str(env["root"] / "state-late"))
    orm.done(env["conn"])
    theirs = orm.first(env["conn"], models.Mosque, id=other)
    stamp = replays.stamp(theirs)
    events_store.write(env["conn"], other, [dict(SATURDAY_DARS, uid="new", created=stamp)])
    replays.sweep(env["conn"], theirs, dt.datetime.fromisoformat(stamp) + dt.timedelta(days=1), full=True)
    # not even the Saturdays of the weeks before (the Saturday right after the stamp may be due: on a Friday it is)
    pending = replays.pending(env["conn"], theirs)
    assert all(
        dt.datetime.fromisoformat(f"{p['day']}T{p['time']}") >= dt.datetime.fromisoformat(stamp) for p in pending
    )
    assert len(pending) <= 1


def test_an_entry_taken_over_from_the_former_programme_file_is_stamped_now(env, tmp_path):
    """The file had no creation date: it is stamped when taken over, so its past Saturdays are not caught up."""
    import json
    from zoneinfo import ZoneInfo

    legacy = tmp_path / "legacy.json"
    legacy.write_text(
        json.dumps(
            {"events": [{"kind": "dars", "title": "Old file", "recurrence": {"weekday": "samedi", "time": "10:00"}}]}
        )
    )
    assert events_store.adopt(env["conn"], env["mid"], legacy) is True
    created = dt.datetime.fromisoformat(events_store.read(env["conn"], env["mid"])[0]["created"])
    now_local = dt.datetime.now(ZoneInfo("Europe/Paris")).replace(tzinfo=None)
    assert abs((created - now_local).total_seconds()) < 120
    res = replays.sweep(env["conn"], _mosque(env), created + dt.timedelta(hours=1), full=True)
    assert res["marked"] == 0 and _missing(env) == []


def test_sweep_reports_the_real_number_of_sessions_marked(env):
    # an INSERT ... ON CONFLICT DO NOTHING may report rowcount -1: the count must stay positive and exact
    _plan(env, SATURDAY_DARS, WEDNESDAY_DARS)
    res = _sweep(env)
    assert res["marked"] == len(_missing(env)) == 10
    assert _sweep(env)["marked"] == 0  # second pass: everything is already there
