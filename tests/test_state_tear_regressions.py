"""Regression tests for bugs found by Tear model testing on Machine and Orchestrator."""

from __future__ import annotations

import datetime as dt
import threading
from collections import OrderedDict
from types import SimpleNamespace
from typing import Any

from PIL import Image

from sada import orchestrator as orch
from sada import setup_mode
from sada.state import Machine, MachineParams, Signals, State

DAY = dt.date(2026, 3, 6)


def _at(h: int, m: int = 0) -> dt.datetime:
    return dt.datetime.combine(DAY, dt.time(h, m))


def _sig(now: dt.datetime, t: float = 1000.0, voice: float = 0.0, silence: float = 0.0) -> Signals:
    return Signals(now=now, t=t, voice_run=voice, silence_run=silence)


def test_pause_and_resume_from_custom_scene_keeps_scene_and_stream():
    """Replay: tpbt1_VFBCVAEB4MV_jLuE-M0DABUeAAAAAAAHHgAAAAAACB4AAAAAIe5uaw"""
    m = Machine([_at(12, 30)], MachineParams())
    m.custom_known = lambda sc: sc == "custom:pause"
    sig = _sig(_at(12, 0))

    m.command("scene", sig, "custom:pause")
    assert m.state == State.CUSTOM and m.scene == "custom:pause" and m.stream_on

    m.command("pause", sig)
    assert m.state == State.PRAYER and m.paused_from == State.CUSTOM

    m.command("resume", sig)
    assert m.state == State.CUSTOM
    assert m.scene == "custom:pause"
    assert m.stream_on is True


def test_replan_while_armed_does_not_abandon_pending_session():
    """Replay: tpbt1_VFBCVAEB0uei1dHDZWMCAAMeAAAAAAAaHgAAAADIGuse"""
    m = Machine([_at(12, 30), _at(13, 30)], MachineParams())
    m.tick(_sig(_at(12, 15), 1060.0))
    assert m.state == State.ARMED and m.idx == 0 and m.rec is not None and m.rec.status == "pending"

    added = m.replan([_at(15, 0)], [{"kind": "dars", "title": "Late Dars"}], _sig(_at(12, 15), 1060.0))
    assert added == 1
    assert m.idx == 0
    assert m.rec is not None and m.rec.planned == "12:30" and m.rec.status == "pending"
    assert not any(r.status == "pending" for r in m.records[: m.idx])


def test_leaving_prayer_clears_stale_cut_session():
    """Replay: tpbt1_VFBCVAEBgc3Z8v37TmQFABEeAAAAAAAJHgAAAAAAAR4AAAAAAAEeAAAAAAAFHgAAAAAE74G3"""
    m = Machine([_at(12, 30), _at(13, 30)], MachineParams())
    m.command("scene", _sig(_at(12, 0), 1000.0), "khutba")
    m.command("auto", _sig(_at(12, 0), 1000.0))
    m.tick(_sig(_at(12, 3), 1150.0, silence=240.0))
    m.tick(_sig(_at(12, 6), 1300.0, silence=240.0))
    assert m.state == State.PRAYER and m.cut[0] is not None

    m.command("start", _sig(_at(12, 6), 1300.0))
    assert m.state == State.KHUTBA
    assert m.cut == (None, None)


def test_end_lost_after_janaza_advances_past_done_planned_session():
    """Replay: tpbt1_VFBCVAEBFS7E_YPg0JoFAAMeAAAAAAAFHgAAAAAADR4AAAAAABgeAAAAAAAAHgAAAAB3XM_f"""
    m = Machine([_at(12, 30), _at(13, 30)], MachineParams())
    m.tick(_sig(_at(12, 15), 1060.0))
    assert m.state == State.ARMED

    m.command("start", _sig(_at(12, 15), 1060.0))
    assert m.state == State.KHUTBA and m.live is not None and m.live.planned == "12:30"

    m.command("janaza", _sig(_at(12, 15), 1060.0), "Untel|note")
    assert m.state == State.JANAZA and m.records[0].status == "done"

    m.end_lost(_sig(_at(12, 15), 1060.0), "signal perdu")
    assert m.state == State.IDLE
    assert m.rec is not None and m.rec.planned == "13:30" and m.rec.status == "pending"

    m.tick(_sig(_at(12, 20), 1210.0, voice=30.0))
    assert m.state == State.IDLE  # must NOT re-arm on the already-done 12:30 session


def test_orchestrator_fresh_rev_matches_status_rev_after_signal_lost_end():
    """Replay: tpbt1_VFBCVAEBAxkeFdZKI4UCAAkSAAAAAAADEgAAAABwurw2"""
    o: Any = object.__new__(orch.Orchestrator)
    o.cfg = SimpleNamespace(
        width=1280, height=720, preview_url="rtmp://preview/test", mosque_name="Test", sim_start=None, face="off"
    )
    now = _at(12, 0)
    o.clock = SimpleNamespace(now=lambda: now, speed=1.0)
    o.vad = SimpleNamespace(runs=lambda: (0.0, 0.0), connected=True, last_db=lambda: -40.0)
    o.presence = o.faces = o.diskwatch = o.gabarit = None
    o.program, o.times_data, o.run_id = [], {}, "20260306_120000"

    class FakeEnc:
        wanted = False
        mic_on = False
        hold = False
        no_fallback = False
        fallback = True
        recording_failed = False
        clean_wanted = True
        recordings = []
        restarts = 0
        lost_wall = 1000.0

        def signal_lost_for(self):
            return 200.0

        def position(self):
            return (1, 0.0)

        def alive(self):
            return self.wanted

        def current_recording(self):
            return None

        def start(self):
            self.wanted = True

        def stop(self):
            self.wanted = False

        def show(self, *a, **k):
            pass

        def set_overlay(self, *a, **k):
            pass

        def mic(self, on):
            self.mic_on = on

    o.encoder = FakeEnc()
    o.machine = Machine([_at(12, 30)], MachineParams(), pos_fn=o.encoder.position)
    o.live_stage = setup_mode.Stage(o.machine, o.encoder)
    o.setup = setup_mode.SetupLease()
    o.rehearsal = None
    o.lock = threading.RLock()
    o._setup_gate = threading.Lock()
    o._stream_since = None
    o._notified_state = None
    o._signal_lost = False
    o._tarawih_open = False
    o._studio_gone_since = None
    o.offair_scene = None
    o._custom_scenes = OrderedDict()
    o.machine.custom_known = o._custom_scenes.__contains__
    o.renderer = SimpleNamespace(
        content=lambda sc, moment: Image.new("RGBA", (16, 16), (0, 0, 0, 0)),
        render_overlays=lambda ov, verse=None: Image.new("RGBA", (16, 16), (0, 0, 0, 0)),
    )
    o.notifier = SimpleNamespace(notify_state=lambda st, m: None)
    o.telemetry = SimpleNamespace(state_changed=lambda a, b: None)
    o.studio_poll = SimpleNamespace(request_end=lambda ts, reason: None)
    o.uploader = SimpleNamespace(envoyer=lambda f: None)
    o._save_sessions = lambda: None
    o.signals = lambda: _sig(now, 1000.0)

    o._sync()
    resp = o.manual("start")
    assert resp["rev"] == resp["status"]["rev"]


def test_orchestrator_clears_offair_scene_when_live_starts_via_tick():
    """Replay: tpbt1_VFBCVAEBGmUVNv3sMmwEAAASAAAAAAANEgAAAAAADBIAAAAAAAkSAAAAANKBp4Q"""
    o: Any = object.__new__(orch.Orchestrator)
    o.cfg = SimpleNamespace(
        width=1280, height=720, preview_url="rtmp://preview/test", mosque_name="Test", sim_start=None, face="off"
    )
    now = [_at(12, 0)]
    t = [1000.0]
    o.clock = SimpleNamespace(now=lambda: now[0], speed=1.0)
    o.vad = SimpleNamespace(runs=lambda: (0.0, 0.0), connected=True, last_db=lambda: -40.0)
    o.presence = o.faces = o.diskwatch = o.gabarit = None
    o.program, o.times_data, o.run_id = [], {}, "20260306_120000"

    class FakeEnc:
        wanted = False
        mic_on = False
        hold = False
        no_fallback = False
        fallback = False
        recording_failed = False
        clean_wanted = True
        recordings = []
        restarts = 0
        lost_for: float | None = None
        lost_wall: float | None = None

        def signal_lost_for(self):
            return self.lost_for

        def position(self):
            return (1, 0.0)

        def alive(self):
            return self.wanted

        def current_recording(self):
            return None

        def start(self):
            self.wanted = True

        def stop(self):
            self.wanted = False
            self.lost_for = None
            self.lost_wall = None

        def show(self, *a, **k):
            pass

        def set_overlay(self, *a, **k):
            pass

        def mic(self, on):
            self.mic_on = on

    enc = FakeEnc()
    o.encoder = enc
    o.machine = Machine([_at(12, 30), _at(13, 30)], MachineParams(), pos_fn=enc.position)
    o.live_stage = setup_mode.Stage(o.machine, enc)
    o.setup = setup_mode.SetupLease()
    o.rehearsal = None
    o.lock = threading.RLock()
    o._setup_gate = threading.Lock()
    o._stream_since = None
    o._notified_state = None
    o._signal_lost = False
    o._tarawih_open = False
    o._studio_gone_since = None
    o.offair_scene = None
    o._custom_scenes = OrderedDict()
    o.machine.custom_known = o._custom_scenes.__contains__
    o.renderer = SimpleNamespace(
        content=lambda sc, moment: Image.new("RGBA", (16, 16), (0, 0, 0, 0)),
        render_overlays=lambda ov, verse=None: Image.new("RGBA", (16, 16), (0, 0, 0, 0)),
    )
    o.notifier = SimpleNamespace(notify_state=lambda st, m: None)
    o.telemetry = SimpleNamespace(state_changed=lambda a, b: None)
    o.studio_poll = SimpleNamespace(request_end=lambda ts, reason: None)
    o.uploader = SimpleNamespace(envoyer=lambda f: None)
    o._save_sessions = lambda: None
    o.signals = lambda: _sig(now[0], t[0])

    # Pick an off-air scene
    o.manual("scene", "khutba")
    assert o.offair_scene == "khutba"

    # Automatic live starts via tick (no status() poll while on air)
    now[0] = _at(12, 30)
    t[0] = 1060.0
    o.machine.tick(o.signals())
    o._sync()
    now[0] = _at(12, 32)
    t[0] = 1120.0
    o.machine.tick(o.signals())
    o._sync()
    assert o.machine.stream_on is True

    # Signal lost ends the live
    enc.lost_for = 200.0
    enc.lost_wall = t[0]
    enc.fallback = True
    o._sync()
    assert o.machine.stream_on is False
    assert o.offair_scene is None
    assert o.status()["preview_scene"] is None
