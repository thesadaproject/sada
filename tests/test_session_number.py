"""Session number of a recurring programme entry: a whole number, the one of its first occurrence, then +1 each."""

from __future__ import annotations

import datetime as dt
import importlib
import json
import os

import pytest
import sqlalchemy as sa

pytest.importorskip("fastapi")

from alembic import command  # noqa: E402
from alembic.operations import Operations  # noqa: E402
from alembic.runtime.migration import MigrationContext  # noqa: E402
from conftest import client  # noqa: E402

from sada import events  # noqa: E402
from sada.backoffice import db, events_store, migrations, replays  # noqa: E402
from sada.backoffice.api import agenda  # noqa: E402
from sada.backoffice.orm import engine  # noqa: E402

SATURDAY_FORM = {
    "kind": "dars", "title": "Explication Lamiyyah al Wardi", "speaker": "Mustapha IZHAR", "series": "Adaab",
    "session": "3", "mode": "weekly", "weekday": "samedi", "time": "18:10", "publish": "1",
}  # fmt: skip


def _event(**more) -> events.Event:
    raw = {
        "uid": "sam", "kind": "dars", "title": "Lamiyyah", "session": 3, "created": "2026-11-09T10:00:00",
        "recurrence": {"weekday": "samedi", "time": "18:10"},
    } | more  # fmt: skip
    return events.parse(raw)


def test_each_occurrence_counts_one_more_from_the_first():
    ev = _event()
    days = [dt.date(2026, 11, d) for d in (14, 21, 28)] + [dt.date(2026, 12, 5)]
    assert [ev.session_on(d) for d in days] == [3, 4, 5, 6]


def test_the_slot_of_the_creation_day_is_gone():
    created_after = _event(created="2026-11-14T19:00:00")  # Saturday 18:10 already passed
    assert created_after.session_on(dt.date(2026, 11, 21)) == 3
    assert created_after.session_on(dt.date(2026, 11, 28)) == 4
    before = _event(created="2026-11-14T09:00:00")
    assert before.session_on(dt.date(2026, 11, 14)) == 3


def test_a_session_not_held_takes_no_number():
    ev = _event(skipped=["2026-11-21"])
    assert [ev.session_on(dt.date(2026, 11, d)) for d in (14, 28)] == [3, 4]
    assert ev.session_on(dt.date(2026, 12, 5)) == 5


def test_instance_carries_the_number_of_its_day_and_without_number_stays_empty():
    assert _event().instance(dt.date(2026, 11, 28)).session == 5
    assert _event(session=None).instance(dt.date(2026, 11, 28)).session is None


def test_one_off_event_keeps_its_number():
    ev = events.parse({"kind": "conference", "title": "x", "session": 2, "date": "2026-12-12", "time": "18:00"})
    assert ev.session_on(dt.date(2026, 12, 12)) == 2


def test_pending_replays_and_import_prefill_follow_the_rank(env):
    mosque = {"id": env["mid"], "slug": "exemple", "timezone": "Europe/Paris"}
    now = dt.datetime(2026, 12, 6, 12, 0)
    raw = {
        "uid": "sam", "kind": "dars", "title": "Lamiyyah", "series": "Adaab", "session": 3,
        "created": "2026-11-09T10:00:00", "recurrence": {"weekday": "samedi", "time": "18:10"},
    }  # fmt: skip
    events_store.write(env["conn"], env["mid"], [raw])
    replays.sweep(env["conn"], mosque, now)
    pending = replays.pending(env["conn"], mosque)
    assert [(p["day"], p["session"]) for p in pending] == [
        ("2026-11-14", 3), ("2026-11-21", 4), ("2026-11-28", 5), ("2026-12-05", 6),
    ]  # fmt: skip
    assert replays.metadata(env["conn"], env["mid"], "sam@2026-11-28")["session_no"] == "5"
    # the 21st was not held: it takes no number, the following ones fall back by one
    replays.transition(env["conn"], env["mid"], "sam", "2026-11-21", replays.MISSING, replays.SKIPPED)
    assert [(p["day"], p["session"]) for p in replays.pending(env["conn"], mosque)] == [
        ("2026-11-14", 3), ("2026-11-28", 4), ("2026-12-05", 5),
    ]  # fmt: skip
    assert "skipped" not in json.loads(
        env["conn"].scalar(sa.text("SELECT data FROM events WHERE uid = 'sam'"))
    )  # derived, never stored


@pytest.mark.parametrize("bad", ["abc", "2.5", "0", "-1"])
def test_the_form_refuses_a_session_that_is_not_a_whole_number_from_one(env, bad):
    r = client(env, "admin").ecrire("/events", {**SATURDAY_FORM, "session": bad})
    assert r.status_code == 422, r.text


def test_the_session_number_stays_optional_and_is_stored_as_an_integer(env):
    c = client(env, "admin")
    assert c.ecrire("/events", {**SATURDAY_FORM, "session": ""}).status_code == 200
    assert c.ecrire("/events", SATURDAY_FORM).status_code == 200
    stored = events_store.read(env["conn"], env["mid"])
    assert "session" not in stored[0] and stored[1]["session"] == 3 and type(stored[1]["session"]) is int


def _freeze_now(monkeypatch, now: dt.datetime) -> None:
    monkeypatch.setattr(agenda, "_agenda_now", lambda ctx: now)


def test_the_list_shows_the_number_of_the_next_occurrence_the_form_keeps_the_first(env, monkeypatch):
    _freeze_now(monkeypatch, dt.datetime(2026, 12, 2, 12, 0))
    c = client(env, "admin")
    uid = c.ecrire("/events", SATURDAY_FORM).json()["id"]
    raw = events_store.read(env["conn"], env["mid"])[0]
    raw["created"] = "2026-11-09T10:00:00"  # entered three Saturdays ago
    events_store.write(env["conn"], env["mid"], [raw])
    item = c.get("/api/v1/events").json()["items"][0]
    assert item["id"] == uid and item["session"] == 3 and item["next"] == "2026-12-05" and item["next_session"] == 6


def test_editing_without_touching_the_number_keeps_the_origin_a_new_number_moves_it(env, monkeypatch):
    _freeze_now(monkeypatch, dt.datetime(2026, 12, 2, 12, 0))  # Wednesday
    c = client(env, "admin")
    uid = c.ecrire("/events", SATURDAY_FORM).json()["id"]
    raw = events_store.read(env["conn"], env["mid"])[0]
    raw["created"] = "2026-11-09T10:00:00"
    events_store.write(env["conn"], env["mid"], [raw])
    assert c.ecrire(f"/events/{uid}", {**SATURDAY_FORM, "title": "Renamed"}, "PUT").status_code == 200
    kept = events_store.read(env["conn"], env["mid"])[0]
    assert kept["created"] == "2026-11-09T10:00:00" and "session_from" not in kept
    assert c.ecrire(f"/events/{uid}", {**SATURDAY_FORM, "session": "10"}, "PUT").status_code == 200
    moved = events.parse(events_store.read(env["conn"], env["mid"])[0])
    assert moved.session_origin == dt.date(2026, 12, 5) and moved.session_on(moved.session_origin) == 10
    assert moved.session_on(dt.date(2026, 12, 12)) == 11


def test_a_new_number_given_after_the_slot_of_the_day_starts_from_the_next_one(env, monkeypatch):
    _freeze_now(monkeypatch, dt.datetime(2026, 12, 5, 19, 0))  # Saturday, 18:10 is gone
    c = client(env, "admin")
    uid = c.ecrire("/events", SATURDAY_FORM).json()["id"]
    assert c.ecrire(f"/events/{uid}", {**SATURDAY_FORM, "session": "10"}, "PUT").status_code == 200
    assert events_store.read(env["conn"], env["mid"])[0]["session_from"] == "2026-12-12"
    _freeze_now(monkeypatch, dt.datetime(2026, 12, 5, 12, 0))  # before the slot: today's counts
    assert c.ecrire(f"/events/{uid}", {**SATURDAY_FORM, "session": "11"}, "PUT").status_code == 200
    assert events_store.read(env["conn"], env["mid"])[0]["session_from"] == "2026-12-05"


def test_pending_past_occurrences_follow_a_changed_number_backwards():
    ev = _event(session=10, session_from="2026-12-05")
    assert [ev.session_on(dt.date(2026, 11, d)) for d in (28, 21, 14)] == [9, 8, 7]
    assert _event(session=2, session_from="2026-12-05").session_on(dt.date(2026, 11, 21)) is None  # before session 1
    assert _event(session=2, session_from="2026-12-05").session_on(dt.date(2026, 11, 28)) == 1


def test_a_day_not_held_before_the_origin_leaves_its_number_to_the_next():
    ev = _event(session=10, session_from="2026-12-05", skipped=["2026-11-21"])
    assert [ev.session_on(dt.date(2026, 11, d)) for d in (28, 14)] == [9, 8]


def test_the_origin_itself_not_held_does_not_use_up_a_number():
    ev = _event(session_from="2026-11-14", skipped=["2026-11-14"])
    assert ev.session_on(dt.date(2026, 11, 21)) == 3


def test_a_time_relative_to_a_prayer_counts_the_slot_of_the_creation_day_by_its_nominal_hour():
    after = {"recurrence": {"weekday": "samedi", "after": "isha", "offset_min": 15}}
    late = _event(created="2026-11-14T23:00:00", **after)  # isha is over: the 14th is gone
    early = _event(created="2026-11-14T09:00:00", **after)
    assert late.session_origin == dt.date(2026, 11, 21) and late.session_on(dt.date(2026, 11, 21)) == 3
    assert early.session_origin == dt.date(2026, 11, 14)


def test_a_malformed_time_does_not_break_the_numbering():
    ev = _event(recurrence={"weekday": "samedi", "time": "25:99"})
    assert ev.session_on(dt.date(2026, 11, 21)) == 4


def test_editing_the_days_restarts_the_count(env, monkeypatch):
    _freeze_now(monkeypatch, dt.datetime(2026, 12, 2, 12, 0))
    c = client(env, "admin")
    uid = c.ecrire("/events", SATURDAY_FORM).json()["id"]
    raw = events_store.read(env["conn"], env["mid"])[0]
    raw["created"] = "2026-11-09T10:00:00"
    events_store.write(env["conn"], env["mid"], [raw])
    assert (
        c.ecrire(f"/events/{uid}", {**SATURDAY_FORM, "weekday": "dimanche", "session": "8"}, "PUT").status_code == 200
    )
    changed = events_store.read(env["conn"], env["mid"])[0]
    assert "session_from" not in changed and changed["created"] != "2026-11-09T10:00:00"


def test_removing_then_adding_the_number(env, monkeypatch):
    _freeze_now(monkeypatch, dt.datetime(2026, 12, 2, 12, 0))
    c = client(env, "admin")
    uid = c.ecrire("/events", SATURDAY_FORM).json()["id"]
    assert c.ecrire(f"/events/{uid}", {**SATURDAY_FORM, "session": ""}, "PUT").status_code == 200
    assert "session" not in events_store.read(env["conn"], env["mid"])[0]
    assert c.ecrire(f"/events/{uid}", {**SATURDAY_FORM, "session": "6"}, "PUT").status_code == 200
    assert events_store.read(env["conn"], env["mid"])[0]["session_from"] == "2026-12-05"


def test_a_legacy_text_number_equal_to_the_form_value_is_not_a_change(env, monkeypatch):
    _freeze_now(monkeypatch, dt.datetime(2026, 12, 2, 12, 0))
    c = client(env, "admin")
    uid = c.ecrire("/events", SATURDAY_FORM).json()["id"]
    raw = events_store.read(env["conn"], env["mid"])[0]
    raw["session"] = "3"  # written by an older version
    events_store.write(env["conn"], env["mid"], [raw])
    assert c.ecrire(f"/events/{uid}", {**SATURDAY_FORM, "title": "Renamed"}, "PUT").status_code == 200
    assert "session_from" not in events_store.read(env["conn"], env["mid"])[0]


def test_the_session_number_is_bounded(env):
    c = client(env, "admin")
    assert c.ecrire("/events", {**SATURDAY_FORM, "session": str(events.MAX_SESSION + 1)}).status_code == 422
    assert c.ecrire("/events", {**SATURDAY_FORM, "session": str(events.MAX_SESSION)}).status_code == 200


def test_the_skipped_days_reach_the_engine_but_are_not_stored(env):
    raw = {
        "uid": "sam", "kind": "dars", "title": "L", "session": 3, "created": "2026-11-09T10:00:00",
        "recurrence": {"weekday": "samedi", "time": "18:10"},
    }  # fmt: skip
    events_store.write(env["conn"], env["mid"], [raw, {**raw, "uid": "nonumber", "session": None}])
    mosque = {"id": env["mid"], "slug": "exemple", "timezone": "Europe/Paris"}
    replays.sweep(env["conn"], mosque, dt.datetime(2026, 12, 6, 12, 0))
    replays.transition(env["conn"], env["mid"], "sam", "2026-11-21", replays.MISSING, replays.SKIPPED)
    read = events_store.read(env["conn"], env["mid"])
    assert read[0]["skipped"] == ["2026-11-21"] and "skipped" not in read[1]
    assert events.parse(read[0]).skipped == frozenset({dt.date(2026, 11, 21)})


def _read_events(path) -> dict[str, dict]:
    with engine(path, db.DEFAULT_DB).connect() as conn:
        return {u: json.loads(d) for u, d in conn.execute(sa.text("SELECT uid, data FROM events"))}


def _load_migration():
    return importlib.import_module("sada.backoffice.schema.versions.0005_session_number_of_the_programme_as_an_integer")


def _run_migration(path, direction: str) -> None:
    with engine(path, db.DEFAULT_DB).begin() as conn, Operations.context(MigrationContext.configure(conn)):
        getattr(_load_migration(), direction)()


def _upgrade_to(path, revision):
    with engine(path, db.DEFAULT_DB).begin() as conn:
        command.upgrade(migrations.config(conn), revision)


def _migrate_entries(path, entries: dict[str, dict]) -> dict[str, dict]:
    """Programme entries written by revision 0004, brought to head: the stored entries by uid."""
    _upgrade_to(path, "0004")
    with engine(path, db.DEFAULT_DB).begin() as conn:
        conn.execute(sa.text("INSERT INTO mosques (slug, name, created_at) VALUES ('m', 'M', 'x')"))
        mid = conn.scalar(sa.text("SELECT id FROM mosques"))
        for i, (uid, raw) in enumerate(entries.items()):
            conn.execute(
                sa.text("INSERT INTO events (mosque_id, uid, data, position) VALUES (:m, :u, :d, :p)"),
                {"m": mid, "u": uid, "d": json.dumps({"uid": uid, "title": f"T-{uid}", **raw}), "p": i},
            )
    db.init(path)
    with engine(path, db.DEFAULT_DB).connect() as conn:
        assert migrations.current(conn) == migrations.head()
        assert migrations.differences(conn) == []
        return {u: json.loads(d) for u, d in conn.execute(sa.text("SELECT uid, data FROM events"))}


ENTRIES = {
    "text": {"session": "3"}, "padded": {"session": " 12 "}, "number": {"session": 4}, "decimal_text": {"session": "3.0"},
    "float": {"session": 7.0}, "words": {"session": "séance 3"}, "half": {"session": "2.5"}, "zero": {"session": "0"},
    "empty": {"session": ""}, "null": {"session": None}, "bool": {"session": True}, "huge": {"session": 3_000_000_000},
    "at_limit": {"session": events.MAX_SESSION}, "none": {},
}  # fmt: skip
CONVERTED = {"text": 3, "padded": 12, "number": 4, "decimal_text": 3, "float": 7, "at_limit": events.MAX_SESSION}
KEPT = {"words": "séance 3", "half": "2.5", "zero": "0", "bool": True, "huge": 3_000_000_000}


def test_migration_converts_text_numbers_to_integers_and_keeps_what_it_drops(tmp_path, caplog):
    """Runs on SQLite, and on PostgreSQL when `SADA_DATABASE_URL` is set (each test has its own schema)."""
    with caplog.at_level("WARNING"):
        got = _migrate_entries(tmp_path / "old.db", ENTRIES)
    for uid, number in CONVERTED.items():
        assert got[uid]["session"] == number and type(got[uid]["session"]) is int and "session_legacy" not in got[uid]
    for uid, value in KEPT.items():
        assert "session" not in got[uid] and got[uid]["session_legacy"] == value
    for uid in ("empty", "null", "none"):
        assert "session" not in got[uid] and "session_legacy" not in got[uid]
    warned = " ".join(r.getMessage() for r in caplog.records if r.levelname == "WARNING")
    assert all(f"T-{uid}" in warned for uid in KEPT) and "T-empty" not in warned


@pytest.mark.skipif(not os.environ.get("SADA_DATABASE_URL"), reason="needs PostgreSQL (SADA_DATABASE_URL)")
def test_migration_on_postgresql_gives_the_same_result(tmp_path):
    with engine(tmp_path / "pg.db", db.DEFAULT_DB).connect() as conn:
        assert conn.dialect.name == "postgresql"
    got = _migrate_entries(tmp_path / "pg.db", ENTRIES)
    assert {u: got[u]["session"] for u in CONVERTED} == CONVERTED
    assert {u: got[u]["session_legacy"] for u in KEPT} == KEPT


def test_migration_is_idempotent_and_its_downgrade_restores_the_dropped_values(tmp_path):
    path = tmp_path / "old.db"
    _migrate_entries(path, ENTRIES)
    first = _read_events(path)
    _run_migration(path, "upgrade")  # a second time
    assert _read_events(path) == first
    _run_migration(path, "downgrade")
    back = _read_events(path)
    assert {u: back[u]["session"] for u in KEPT} == KEPT and "session_legacy" not in back["words"]
    assert back["text"]["session"] == 3


def test_without_a_starting_number_no_occurrence_carries_one(env):
    c = client(env, "admin")
    c.ecrire("/events", {**SATURDAY_FORM, "session": ""})
    raw = events_store.read(env["conn"], env["mid"])[0]
    raw["created"] = "2026-11-09T10:00:00"
    events_store.write(env["conn"], env["mid"], [raw])
    item = c.get("/api/v1/events").json()["items"][0]
    assert item["session"] is None and item["next_session"] is None  # nothing for the list to show
    mosque = {"id": env["mid"], "slug": "exemple", "timezone": "Europe/Paris"}
    replays.sweep(env["conn"], mosque, dt.datetime(2026, 12, 6, 12, 0))
    pending = replays.pending(env["conn"], mosque)
    assert pending and all(p["session"] is None for p in pending)
    assert replays.metadata(env["conn"], env["mid"], f"{raw['uid']}@2026-11-28")["session_no"] == ""
    assert events.parse(raw).instance(dt.date(2026, 11, 28)).session is None
