"""The orchestrator's waking hours: awake around the agenda, asleep the rest of the time.

What must hold: the machine is woken ten minutes before a slot and never stopped while a live, a setup lease
or an agenda it cannot read says otherwise; a sleep is sent once, a wake is repeated until it holds; and an
installation that did not opt in keeps exactly today's behaviour (never a sleep order).
"""

from __future__ import annotations

import datetime as dt

import pytest

from sada.backoffice import agenda_power, models, orm, setup_session, studio_plan

UTC = dt.timezone.utc


def slot(starts_in_min: float, lasts_min: float = 60.0, now: float | None = None) -> studio_plan.Slot:
    now = 1_800_000_000.0 if now is None else now
    starts = dt.datetime.fromtimestamp(now + starts_in_min * 60, UTC)
    return studio_plan.Slot("dars-0", "programme", "dars", "Dars", starts, starts + dt.timedelta(minutes=lasts_min))


NOW = 1_800_000_000.0


# ------------------------------------------------------------------ the decision


def test_nothing_on_the_agenda_means_asleep():
    w = agenda_power.window(NOW, [])
    assert (w.awake, w.action, w.reason) == (False, "sleep", "idle")


def test_a_slot_further_than_the_lead_is_not_a_reason_to_wake():
    assert agenda_power.window(NOW, [slot(30)]).awake is False


def test_the_machine_is_woken_ten_minutes_before_a_slot():
    w = agenda_power.window(NOW, [slot(5)])
    assert w.awake is True and w.action == "wake" and w.reason == "slot"
    assert w.until == pytest.approx(NOW + 5 * 60 + 3600 + agenda_power.RELEASE_S)


def test_the_lead_is_ten_minutes():
    assert agenda_power.LEAD_S == 600
    assert agenda_power.window(NOW, [slot(11)]).awake is False
    assert agenda_power.window(NOW, [slot(9.5)]).awake is True


def test_a_running_slot_keeps_the_machine_awake_and_forgets_it_after_the_grace():
    running = slot(-20, lasts_min=60)
    assert agenda_power.window(NOW, [running]).reason == "slot"
    after = NOW + 60 * 60 + agenda_power.RELEASE_S + 1
    assert agenda_power.window(after, [running]).awake is False


def test_a_live_on_air_never_sleeps_the_machine():
    w = agenda_power.window(NOW, [])
    assert (w.awake, w.reason, w.until) == (False, "idle", None)
    w = agenda_power.window(NOW, [], live=True)
    assert (w.awake, w.reason, w.until) == (True, "live", None)


def test_a_setup_session_keeps_the_machine_awake_until_its_lease_ends():
    w = agenda_power.window(NOW, [], setup_until=NOW + 30)
    assert (w.awake, w.reason) == (True, "setup")
    assert agenda_power.window(NOW, [], setup_until=NOW - 1).awake is False


def test_the_latest_slot_of_the_day_decides_how_long_the_machine_stays_up():
    w = agenda_power.window(NOW, [slot(5, 60), slot(6, 120)])
    assert w.until == pytest.approx(NOW + 6 * 60 + 120 * 60 + agenda_power.RELEASE_S)


# ------------------------------------------------------------------ the orders


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A mosque with an orchestrator and a fake platform hook."""
    from sada.backoffice import db

    path = tmp_path / "sada.db"
    db.init(path)
    conn = db.connect(path)
    mid = db.create_mosque(conn, "mosquee-test", "Mosquée de test", orchestrator_url="http://orch:8088")
    mosque = orm.first(conn, models.Mosque, id=mid)
    assert mosque is not None
    conn.close()
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(agenda_power, "_sent", {})
    monkeypatch.setattr(studio_plan, "current_order", lambda c, m, now=None: (_order(False), []))
    monkeypatch.setattr(setup_session, "current", lambda c, mid, now=None: None)
    yield path, mosque, sent


def _order(live: bool):
    return studio_plan.Order(
        studio_plan.LIVE if live else studio_plan.STANDBY,
        "manual" if live else None,
        "manual" if live else "idle",
        None,
        None,
    )


def test_a_wake_is_sent_once_then_repeated_and_a_sleep_only_once(world):
    path, mosque, sent = world
    from sada.backoffice import db

    def send(slug, action):
        sent.append((slug, action))
        return True

    agenda_power.sweep(path, send, now=NOW)
    assert sent == [("mosquee-test", "sleep")]  # nothing on the agenda: it may sleep
    agenda_power.sweep(path, send, now=NOW + 10)
    assert sent == [("mosquee-test", "sleep")]  # no order repeated
    agenda_power._sent["mosquee-test"] = ("wake", 0.0)  # a wake was sent, a sleep must follow a wake
    agenda_power.sweep(path, send, now=NOW + 20)
    assert sent[-1] == ("mosquee-test", "sleep")

    conn = db.connect(path)
    try:
        agenda_power.apply(conn, mosque, send, now=NOW)  # still idle, already told: nothing sent
    finally:
        conn.close()
    assert len(sent) == 2


def test_a_wake_is_repeated_while_it_holds(world, monkeypatch):
    path, mosque, sent = world
    from sada.backoffice import db

    monkeypatch.setattr(studio_plan, "current_order", lambda c, m, now=None: (_order(True), []))
    monkeypatch.setattr(agenda_power, "sweep", agenda_power.sweep)

    def send(slug, action):
        sent.append((slug, action))
        return True

    conn = db.connect(path)
    try:
        agenda_power.apply(conn, mosque, send, now=NOW)
        agenda_power.apply(conn, mosque, send, now=NOW + 10)
        assert sent == [("mosquee-test", "wake")]  # too soon to repeat
        agenda_power.apply(conn, mosque, send, now=NOW + agenda_power.PERIOD_S + 1)
    finally:
        conn.close()
    assert sent == [("mosquee-test", "wake"), ("mosquee-test", "wake")]


def test_an_unreadable_agenda_leaves_the_machine_alone(world, monkeypatch):
    path, mosque, sent = world
    from sada.backoffice import db

    def boom(c, m, now=None):
        raise ValueError("no agenda today")

    monkeypatch.setattr(studio_plan, "current_order", boom)
    conn = db.connect(path)
    try:
        w = agenda_power.apply(conn, mosque, lambda s, a: sent.append((s, a)) or True, now=NOW)
    finally:
        conn.close()
    assert sent == []  # neither a wake nor a sleep: a calendar bug never stops a live
    assert w.awake is True and w.reason == "unknown"


def test_a_failing_platform_hook_is_not_an_error(world):
    path, mosque, _sent = world
    from sada.backoffice import db

    def hook(slug, action):
        raise RuntimeError("platform down")

    conn = db.connect(path)
    try:
        agenda_power.apply(conn, mosque, hook, now=NOW)  # must not raise
    finally:
        conn.close()


def test_the_sweep_is_off_until_the_installation_asks_for_it(monkeypatch):
    import threading

    monkeypatch.delenv(agenda_power.ENV, raising=False)
    assert agenda_power.enabled() is False
    assert agenda_power.start("/nonexistent", threading.Event()) is None
    monkeypatch.setenv(agenda_power.ENV, "1")
    assert agenda_power.enabled() is True


def test_the_sweep_only_sends_orders_for_mosques_that_have_an_orchestrator(world, monkeypatch):
    path, mosque, sent = world
    from sada.backoffice import db

    conn = db.connect(path)
    try:
        db.update_mosque(conn, mosque["id"], orchestrator_url="")
    finally:
        conn.close()
    agenda_power.sweep(path, lambda s, a: sent.append((s, a)) or True, now=NOW)
    assert sent == []
