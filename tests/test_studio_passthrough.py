"""The live state's revision (`rev`) and who composes the picture (`compositing`).

* `rev` grows at every mutation of the state (commands, overlays, mute, transition, and the automatic switches),
  and every command answers with the whole state after it and its `rev`;
* the Studio composes the picture whoever publishes: see also `test_relay_only.py`.
"""

from __future__ import annotations

import datetime as dt

from test_setup_mode import make

from sada.state import REV_CLOCK, Machine, MachineParams, Signals, _RevClock

DAY = dt.datetime(2026, 11, 20)


def sig(hh: int, mm: int, t: float = 0.0, voice: float = 0.0, silence: float = 0.0) -> Signals:
    return Signals(now=DAY.replace(hour=hh, minute=mm), t=t, voice_run=voice, silence_run=silence)


# ------------------------------------------------------------------ rev, in the machine


def test_rev_grows_at_every_command_and_setter():
    m = Machine([DAY.replace(hour=13)], MachineParams(), extras=[{}])
    revs = [m.status()["rev"]]
    m.command("scene", sig(12, 0), "priere")
    revs.append(m.status()["rev"])
    m.command("auto", sig(12, 0))
    revs.append(m.rev)
    m.command("auto", sig(12, 0))  # nothing visible changes: still a new revision (the answer orders polls)
    revs.append(m.rev)
    m.set_overlay("banner", {"visible": True, "title": "Soirée"})
    revs.append(m.rev)
    m.set_mute(True)
    revs.append(m.rev)
    m.set_transition("cut")
    revs.append(m.rev)
    m.command("janaza", sig(12, 0), "Untel")
    revs.append(m.rev)
    m.command("bogus", sig(12, 0))  # unknown command: refused, nothing mutated, no revision
    revs.append(m.rev)
    assert all(b > a for a, b in zip(revs[:-2], revs[1:-1], strict=True)), revs
    assert revs[-1] == revs[-2]


def test_rev_grows_on_an_automatic_switch_and_stays_while_nothing_changes():
    m = Machine([DAY.replace(hour=13)], MachineParams(), extras=[{}])
    r0 = m.status()["rev"]
    m.tick(sig(12, 0, t=1.0))  # far from the session: IDLE stays IDLE
    assert m.status()["rev"] == r0
    m.tick(sig(12, 50, t=2.0))  # T-10: the window is armed by the machine itself
    assert m.state.value == "ARMED"
    r1 = m.status()["rev"]
    assert r1 > r0
    m.tick(sig(12, 59, t=3.0))  # T-1: the stream starts on the "before" screen
    assert m.state.value == "BEFORE" and m.status()["rev"] > r1


def test_rev_sees_a_change_made_outside_the_commands():
    """The studio link renames the session on air directly: the status still carries a newer revision."""
    m = Machine([DAY.replace(hour=13)], MachineParams(), extras=[{}])
    m.start_adhoc(sig(12, 0), "dars", "Premier titre")
    r0 = m.status()["rev"]
    m.live.title = "Titre corrigé"
    assert m.status()["rev"] > r0


def test_rev_is_one_sequence_for_every_machine_and_survives_a_restart():
    a = Machine([], MachineParams())
    b = Machine([], MachineParams())  # e.g. the rehearsal stage, built after the live one
    assert b.rev > a.rev
    a.touch()
    assert a.rev > b.rev
    # a restarted process starts from the wall clock: above what the old one handed out
    later = _RevClock(lambda: (REV_CLOCK.next() + 10_000) / 1000)
    assert later.next() > a.rev
    # a clock set back never makes it go down
    clock = iter([5.0, 1.0, 1.0])
    back = _RevClock(lambda: next(clock))
    x, y, z = back.next(), back.next(), back.next()
    assert x < y < z


def test_playing_event_is_the_session_on_air():
    m = Machine([DAY.replace(hour=13)], MachineParams(), extras=[{"kind": "dars", "title": "Planifié"}])
    assert m.status()["playing_event"]["title"] == "Planifié"


# ------------------------------------------------------------------ rev, in the orchestrator's answers


def test_every_command_answers_with_the_whole_state_and_its_rev(monkeypatch):
    o = make(monkeypatch)
    before = o.status()["rev"]
    seen = [before]
    for res in (
        o.manual("scene", "priere"),
        o.set_overlay("qr", {"visible": True, "url": "https://sada.example/don"}),
        o.set_mute(True),
        o.set_transition("cut"),
        o.manual("pause"),
        o.manual("auto"),
        o.manual("janaza", "Untel"),
        o.manual("tarawih"),  # refused (no tarawih tonight): still a fresh state
        o.manual("stop"),
    ):
        assert isinstance(res["rev"], int) and res["rev"] == res["status"]["rev"]
        assert res["compositing"] == res["status"]["compositing"] == "studio"
        assert {"state", "scene", "overlays", "mic_muted", "transition", "setup"} <= set(res["status"])
        seen.append(res["rev"])
    assert all(b > a for a, b in zip(seen, seen[1:], strict=False)), seen
    assert o.status()["rev"] == seen[-1]  # no change since the last command: same revision


def test_the_rehearsal_stage_answers_with_its_own_rev_in_the_setup_block(monkeypatch, tmp_path):
    o = make(monkeypatch)
    o.run_dir = tmp_path
    o.set_setup(True, 60)
    res = o.manual("scene", "priere", setup=True)
    block = res["status"]["setup"]
    assert block["rev"] == res["rev"] == o.rehearsal.machine.rev
    assert block["compositing"] == res["compositing"] == "studio"


# ------------------------------------------------------------------ the back office tells who feeds the relay


def test_internal_studio_live_says_who_publishes(env, monkeypatch):
    from conftest import client

    from sada.backoffice import internal, studio_publisher

    internal_client = client(env, headers={"X-Internal-Token": internal.local_token()})
    monkeypatch.setattr(studio_publisher, "editor", lambda conn, mosque: (True, "device"))
    body = internal_client.get("/api/v1/internal/studio-live").json()
    assert body["publisher"] == "device"
    monkeypatch.setattr(studio_publisher, "editor", lambda conn, mosque: (True, None))
    assert internal_client.get("/api/v1/internal/studio-live").json()["publisher"] is None
    monkeypatch.setattr(studio_publisher, "editor", lambda conn, mosque: (False, None))  # relay API silent
    body = internal_client.get("/api/v1/internal/studio-live").json()
    assert "publisher" not in body


def test_editor_reads_the_relay_once_and_knows_when_it_is_silent(env, monkeypatch):
    from sada.backoffice import live_watch, studio_publisher

    mosque = {"id": env["mid"], "slug": "m"}
    calls = []
    monkeypatch.setattr(live_watch, "publisher_info", lambda path, timeout=1.0: calls.append(path) or None)
    assert studio_publisher.editor(env["conn"], mosque) == (False, None)
    monkeypatch.setattr(live_watch, "publisher_info", lambda path, timeout=1.0: {"ready": False, "type": "", "id": ""})
    assert studio_publisher.editor(env["conn"], mosque) == (True, None)
    studio_publisher.record(env["conn"], mosque, studio_publisher.Who("device", device_id=None, label="Studio"))
    monkeypatch.setattr(
        live_watch, "publisher_info", lambda path, timeout=1.0: {"ready": True, "type": "webRTCSession", "id": "x"}
    )
    assert studio_publisher.editor(env["conn"], mosque) == (True, "device")
    assert len(calls) == 1
