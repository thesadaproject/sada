"""The BEFORE preview announces the class about to start, as the engine does on air.

Before its start time, the engine already carries the armed class on the BEFORE screen; the preview
used to only know a class once started and fell back to the khutba title.
"""

import datetime as dt

import pytest

pytest.importorskip("fastapi")

from sada import events as events_mod  # noqa: E402
from sada.backoffice import db, events_store, live, prayer_times  # noqa: E402
from sada.backoffice import screens as bo_screens  # noqa: E402


def _dans(env, minutes: int) -> dt.datetime:
    mosque = {"id": env["mid"]}
    now = dt.datetime.now(dt.UTC).astimezone(db.timezone(mosque)).replace(tzinfo=None)
    return now + dt.timedelta(minutes=minutes)


def test_avant_un_dars_l_apercu_annonce_le_dars(env, monkeypatch):
    debut = _dans(env, 20)
    if debut.date() != _dans(env, 0).date():
        pytest.skip("too close to midnight")
    hhmm = f"{debut:%H:%M}"
    dars = {
        "uid": "d1",
        "kind": "dars",
        "title": "Simplification des règles des actes cultuels",
        "recurrence": {"weekday": events_mod.JOURS[debut.weekday()], "time": hhmm},
    }
    monkeypatch.setattr(events_store, "read", lambda conn, mid: [dars])
    monkeypatch.setattr(prayer_times, "times", lambda conn, mosque: None)
    monkeypatch.setattr(live, "status_cached", lambda mosque: {"session": {"planned": hhmm}})

    m = bo_screens.moment_reel({"id": env["mid"]}, env["conn"])

    assert m.planned is not None and f"{m.planned:%H:%M}" == hhmm
    assert m.event is not None and m.event["title"] == dars["title"]


def test_sans_seance_prevue_aucun_cours_invente(env, monkeypatch):
    monkeypatch.setattr(events_store, "read", lambda conn, mid: [])
    monkeypatch.setattr(prayer_times, "times", lambda conn, mosque: None)
    monkeypatch.setattr(live, "status_cached", lambda mosque: {})

    m = bo_screens.moment_reel({"id": env["mid"]}, env["conn"])

    assert m.event is None
