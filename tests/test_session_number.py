"""Session number of a recurring programme entry: a whole number, the one of its first occurrence, then +1 each."""

from __future__ import annotations

import datetime as dt
import json

import pytest
import sqlalchemy as sa

pytest.importorskip("fastapi")

from alembic import command  # noqa: E402
from conftest import client  # noqa: E402

from sada import events  # noqa: E402
from sada.backoffice import db, events_store, migrations, replays  # noqa: E402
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


def test_the_list_shows_the_number_of_the_next_occurrence_the_form_keeps_the_first(env):
    c = client(env, "admin")
    uid = c.ecrire("/events", SATURDAY_FORM).json()["id"]
    raw = events_store.read(env["conn"], env["mid"])[0]
    raw["created"] = "2026-11-09T10:00:00"  # entered three Saturdays ago
    events_store.write(env["conn"], env["mid"], [raw])
    item = c.get("/api/v1/events").json()["items"][0]
    assert item["id"] == uid and item["session"] == 3 and item["next_session"] >= 3
    nxt = dt.date.fromisoformat(item["next"])
    assert item["next_session"] == 3 + max(0, (nxt - dt.date(2026, 11, 14)).days // 7)


def test_editing_without_touching_the_number_keeps_the_origin_a_new_number_moves_it(env):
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
    origin = moved.session_origin()
    assert origin >= dt.date.today() - dt.timedelta(days=0) and moved.session_on(origin) == 10
    assert moved.session_on(origin + dt.timedelta(days=7)) == 11


def _upgrade_to(path, revision):
    with engine(path, db.DEFAULT_DB).begin() as conn:
        command.upgrade(migrations.config(conn), revision)


def test_migration_converts_text_numbers_to_integers_and_drops_the_others(tmp_path):
    path = tmp_path / "old.db"
    _upgrade_to(path, "0004")
    entries = {
        "text": {"uid": "text", "session": "3"}, "padded": {"uid": "padded", "session": " 12 "},
        "number": {"uid": "number", "session": 4}, "words": {"uid": "words", "session": "séance 3"},
        "decimal": {"uid": "decimal", "session": "2.5"}, "zero": {"uid": "zero", "session": "0"},
        "empty": {"uid": "empty", "session": ""}, "none": {"uid": "none"},
    }  # fmt: skip
    with engine(path, db.DEFAULT_DB).begin() as conn:
        conn.execute(sa.text("INSERT INTO mosques (slug, name, created_at) VALUES ('m', 'M', 'x')"))
        mid = conn.scalar(sa.text("SELECT id FROM mosques"))
        for i, (uid, raw) in enumerate(entries.items()):
            conn.execute(
                sa.text("INSERT INTO events (mosque_id, uid, data, position) VALUES (:m, :u, :d, :p)"),
                {"m": mid, "u": uid, "d": json.dumps(raw), "p": i},
            )
    db.init(path)
    with engine(path, db.DEFAULT_DB).connect() as conn:
        assert migrations.current(conn) == migrations.head()
        assert migrations.differences(conn) == []
        got = {u: json.loads(d).get("session") for u, d in conn.execute(sa.text("SELECT uid, data FROM events"))}
    assert got == {
        "text": 3, "padded": 12, "number": 4, "words": None, "decimal": None, "zero": None, "empty": None, "none": None,
    }  # fmt: skip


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
