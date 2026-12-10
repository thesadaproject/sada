"""Tear model tests for Sada's live state machine (`sada/state.py`) and orchestrator (`sada/orchestrator.py`)."""

from __future__ import annotations

import datetime as dt
import sys
import threading
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sada import orchestrator as orch  # noqa: E402
from sada import setup_mode  # noqa: E402
from sada.state import SESSION_STATES, Machine, MachineParams, Signals, State  # noqa: E402
from tests.tear.tear_host import TearAssertError, serve  # noqa: E402


def _body(st: dict) -> dict:
    return {k: v for k, v in st.items() if k != "rev"}


class MachineModel:
    def __init__(self) -> None:
        self.m: Machine | None = None
        self.now = dt.datetime(2026, 3, 6, 12, 0, 0)
        self.t = 1000.0
        self.pos = 0.0
        self.prev_status: dict | None = None
        self.expect_rev_bump = False
        self.last_action: dict | None = None

    def info(self) -> dict:
        return {
            "id": "machine-invariants",
            "description": "State, session, flag, and rev invariants of sada.state.Machine",
            "maxSteps": 25,
            "hosts": ["machine"],
        }

    def open(self, seed: int, bug: str | None) -> None:
        day = dt.date(2026, 3, 6)
        self.now = dt.datetime(2026, 3, 6, 12, 0, 0)
        self.t = 1000.0
        self.pos = 0.0
        self.expect_rev_bump = False
        self.last_action = None
        variant = seed % 3
        if variant == 0:
            sessions = [dt.datetime.combine(day, dt.time(12, 30)), dt.datetime.combine(day, dt.time(13, 30))]
            extras = [{}, {}]
        elif variant == 1:
            sessions = [dt.datetime.combine(day, dt.time(12, 30)), dt.datetime.combine(day, dt.time(13, 30))]
            extras = [{}, {"kind": "dars", "title": "Fiqh", "speaker": "Imam"}]
        else:
            sessions = [dt.datetime.combine(day, dt.time(12, 30)), dt.datetime.combine(day, dt.time(21, 0))]
            extras = [
                {},
                {"kind": "tarawih", "title": "Tarawih", "mode": "audio", "offset_min": 10.0, "reciters": ["A", "B"]},
            ]
        self.m = Machine(sessions, MachineParams(), pos_fn=lambda: (1, self.pos), extras=extras)
        self.m.custom_known = lambda sc: sc == "custom:pause"
        self.m.fajr_at = lambda d: dt.datetime.combine(d, dt.time(5, 30))
        self.prev_status = self.m.status()

    def _sig(self, voice: float = 0.0, silence: float = 0.0, face: float | None = None) -> Signals:
        return Signals(now=self.now, t=self.t, voice_run=voice, silence_run=silence, face_run=face)

    def choices(self) -> list[dict]:
        return [
            {"weight": 3, "action": {"op": "tick", "dt_min": 5, "dt_s": 150, "mode": "voice"}},
            {"weight": 4, "action": {"op": "tick", "dt_min": 3, "dt_s": 150, "mode": "silence"}},
            {"weight": 3, "action": {"op": "tick", "dt_min": 1, "dt_s": 50, "mode": "silence"}},
            {"weight": 2, "action": {"op": "tick", "dt_min": 15, "dt_s": 60, "mode": "neutral"}},
            {"weight": 2, "action": {"op": "tick", "dt_min": 1, "dt_s": 60, "mode": "face_gone"}},
            {"weight": 2, "action": {"op": "cmd", "cmd": "start"}},
            {"weight": 2, "action": {"op": "cmd", "cmd": "stop"}},
            {"weight": 2, "action": {"op": "cmd", "cmd": "pause"}},
            {"weight": 2, "action": {"op": "cmd", "cmd": "resume"}},
            {"weight": 2, "action": {"op": "cmd", "cmd": "auto"}},
            {"weight": 2, "action": {"op": "cmd", "cmd": "skip"}},
            {"weight": 1, "action": {"op": "cmd", "cmd": "cancel"}},
            {"weight": 1, "action": {"op": "cmd", "cmd": "extend", "arg": "5"}},
            {"weight": 2, "action": {"op": "cmd", "cmd": "janaza", "arg": "Untel|note"}},
            {"weight": 1, "action": {"op": "cmd", "cmd": "tarawih"}},
            {"weight": 1, "action": {"op": "cmd", "cmd": "next_reciter"}},
            {"weight": 2, "action": {"op": "cmd", "cmd": "scene", "arg": "avant"}},
            {"weight": 2, "action": {"op": "cmd", "cmd": "scene", "arg": "khutba"}},
            {"weight": 2, "action": {"op": "cmd", "cmd": "scene", "arg": "priere"}},
            {"weight": 2, "action": {"op": "cmd", "cmd": "scene", "arg": "termine"}},
            {"weight": 2, "action": {"op": "cmd", "cmd": "scene", "arg": "dars"}},
            {"weight": 3, "action": {"op": "cmd", "cmd": "scene", "arg": "custom:pause"}},
            {"weight": 1, "action": {"op": "start_adhoc", "kind": "dars"}},
            {"weight": 1, "action": {"op": "end_adhoc"}},
            {"weight": 2, "action": {"op": "end_lost"}},
            {"weight": 1, "action": {"op": "end_planned"}},
            {"weight": 2, "action": {"op": "replan"}},
            {"weight": 1, "action": {"op": "new_day"}},
            {"weight": 1, "action": {"op": "overlay"}},
            {"weight": 1, "action": {"op": "mute"}},
        ]

    def act(self, action: dict) -> dict:
        assert self.m is not None
        m = self.m
        self.last_action = action
        self.expect_rev_bump = False
        op = action["op"]
        res: dict = {"op": op}
        if op == "tick":
            self.now += dt.timedelta(minutes=action["dt_min"])
            self.t += float(action["dt_s"])
            self.pos += float(action["dt_s"])
            mode = action["mode"]
            if mode == "voice":
                sig = self._sig(voice=30.0, silence=0.0, face=0.0)
            elif mode == "silence":
                sig = self._sig(voice=0.0, silence=240.0, face=60.0)
            elif mode == "face_gone":
                sig = self._sig(voice=0.0, silence=40.0, face=60.0)
            else:
                sig = self._sig()
            m.tick(sig)
        elif op == "cmd":
            self.expect_rev_bump = True
            res["msg"] = m.command(action["cmd"], self._sig(), action.get("arg"))
        elif op == "start_adhoc":
            res["msg"] = m.start_adhoc(self._sig(), action["kind"], "Studio Live")
        elif op == "end_adhoc":
            res["msg"] = m.end_adhoc(self._sig())
        elif op == "end_lost":
            res["msg"] = m.end_lost(self._sig(), "signal perdu")
        elif op == "end_planned":
            res["msg"] = m.end_planned(self._sig(), "fin studio")
        elif op == "replan":
            extra_t = dt.datetime.combine(self.now.date(), dt.time(15, 0))
            res["added"] = m.replan([extra_t], [{"kind": "dars", "title": "Late Dars"}], self._sig())
        elif op == "new_day":
            nxt = self.now.date() + dt.timedelta(days=1)
            self.now = dt.datetime.combine(nxt, dt.time(0, 5))
            self.t += 60.0
            res["ok"] = m.new_day([dt.datetime.combine(nxt, dt.time(12, 30))], [{}], self._sig())
        elif op == "overlay":
            self.expect_rev_bump = True
            cur = bool(m.overlays["logo"]["visible"])
            m.set_overlay("logo", {"visible": not cur})
        elif op == "mute":
            self.expect_rev_bump = True
            m.set_mute(not m.mic_muted)
        res["state"] = m.state.value
        return res

    def check(self) -> None:
        assert self.m is not None and self.prev_status is not None
        m = self.m
        st = m.status()
        prev = self.prev_status

        # 1. rev monotonicity & change detection
        if st["rev"] < prev["rev"]:
            raise TearAssertError(
                "rev_monotonic", f"rev decreased: {prev['rev']} -> {st['rev']}", prev["rev"], st["rev"]
            )
        if _body(st) != _body(prev) and st["rev"] <= prev["rev"]:
            raise TearAssertError(
                "rev_bump_on_change", f"status changed without rev bump ({st['rev']})", prev["rev"] + 1, st["rev"]
            )
        if self.expect_rev_bump and st["rev"] <= prev["rev"]:
            raise TearAssertError(
                "rev_bump_on_cmd", f"command did not bump rev ({st['rev']})", prev["rev"] + 1, st["rev"]
            )
        self.prev_status = st

        # 2. CUSTOM state must always have a custom_scene (and stream_on)
        if m.state == State.CUSTOM and (m.scene is None or not m.stream_on):
            raise TearAssertError(
                "custom_missing_scene", f"state=CUSTOM but scene={m.scene!r}, stream_on={m.stream_on}"
            )

        # 3. Live session consistency
        open_recs = [r for r in m.records if r.status == "live" or (r.status == "janaza" and r.end_clock is None)]
        if m.state in SESSION_STATES:
            if m.live is None or m.live.status != "live":
                raise TearAssertError("session_without_live", f"state={m.state.value} but live={m.live}")
        elif m.state == State.JANAZA:
            if m.live is None or m.live.status != "janaza":
                raise TearAssertError("janaza_without_live", f"state=JANAZA but live={m.live}")
        elif m.state != State.PRAYER or m.paused_from is None:
            if m.live is not None:
                raise TearAssertError(
                    "dangling_live", f"state={m.state.value} paused={m.paused_from} but live={m.live}"
                )
        if m.live is None and open_recs:
            raise TearAssertError("orphan_open_record", f"live is None but open records exist: {open_recs}")
        if m.live is not None and open_recs != [m.live]:
            raise TearAssertError("multiple_open_records", f"live={m.live} but open_recs={open_recs}")

        # 4. Paused consistency
        if m.paused_from is not None and m.state != State.PRAYER:
            raise TearAssertError("paused_outside_prayer", f"paused_from={m.paused_from} in state={m.state.value}")

        # 5. Cut session must not linger outside PRAYER
        if m.cut[0] is not None and m.state != State.PRAYER:
            raise TearAssertError("stale_cut_session", f"cut={m.cut} still set in state={m.state.value}")

        # 6. Planned index & live alignment
        if not (0 <= m.idx <= len(m.sessions)):
            raise TearAssertError("idx_out_of_bounds", f"idx={m.idx} len={len(m.sessions)}")
        for i, r in enumerate(m.records):
            if r.index != i:
                raise TearAssertError("record_index_mismatch", f"records[{i}].index == {r.index}")
        abandoned = [r for r in m.records[: m.idx] if r.status == "pending"]
        if abandoned:
            raise TearAssertError(
                "pending_behind_idx",
                f"m.idx={m.idx} skipped past pending planned session(s): {[r.planned for r in abandoned]}",
            )
        if (
            not m.override
            and m.state in (State.ARMED, State.BEFORE)
            and m.rec is not None
            and m.rec.status != "pending"
        ):
            raise TearAssertError(
                "waiting_for_non_pending",
                f"state={m.state.value} waiting for {m.rec.planned} with status={m.rec.status}",
            )

        # 7. _adhoc never leaked
        if m._adhoc is not None:
            raise TearAssertError("leaked_adhoc", f"_adhoc={m._adhoc} leaked after {self.last_action}")

        # 8. manual_live off when stream_on is False
        if not m.stream_on and m.manual_live:
            raise TearAssertError(
                "manual_live_while_offair", f"manual_live=True while stream_on=False (state={m.state.value})"
            )

    def snapshot(self) -> dict:
        if self.m is None:
            return {}
        return {
            "state": self.m.state.value,
            "scene": self.m.scene,
            "idx": self.m.idx,
            "override": self.m.override,
            "paused_from": self.m.paused_from.value if self.m.paused_from else None,
            "manual_live": self.m.manual_live,
            "live": self.m.live.planned if self.m.live else None,
            "cut": self.m.cut[0].planned if self.m.cut[0] else None,
            "rev": self.m.rev,
        }

    def close(self) -> None:
        self.m = None


class _FakeEncoder:
    def __init__(self) -> None:
        self.wanted = False
        self.mic_on = False
        self.hold = False
        self.no_fallback = False
        self.fallback = False
        self.recording_failed = False
        self.clean_wanted = True
        self.recordings: list[tuple[str, str | None]] = []
        self.restarts = 0
        self.lost_for: float | None = None
        self.lost_wall: float | None = None
        self.pos = 0.0
        self.last_scene: str | None = None

    def signal_lost_for(self) -> float | None:
        return self.lost_for

    def position(self) -> tuple[int, float]:
        return (1, self.pos)

    def alive(self) -> bool:
        return self.wanted

    def current_recording(self) -> str | None:
        return "rec1.mp4" if self.wanted else None

    def start(self) -> None:
        self.wanted = True

    def stop(self) -> None:
        self.wanted = False
        self.lost_for = None
        self.lost_wall = None

    def show(self, scene: str, full: bool, img, transition: str = "cut") -> None:
        self.last_scene = scene

    def set_overlay(self, img) -> None:
        pass

    def mic(self, on: bool) -> None:
        self.mic_on = on


class OrchestratorModel:
    """Drives Orchestrator (manual, _sync, _follow_signal, _follow_editor, status, rev, offair_scene)."""

    def __init__(self) -> None:
        self.o: Any = None
        self.enc: _FakeEncoder | None = None
        self.now = dt.datetime(2026, 3, 6, 12, 0, 0)
        self.t = 1000.0
        self.last_resp: dict | None = None
        self.prev_rev = 0
        self.stream_was_on_since_offair = False
        self.last_action: dict | None = None

    def info(self) -> dict:
        return {
            "id": "orchestrator-invariants",
            "description": "Orchestrator rev alignment, offair_scene lifecycle, signal loss and encoder sync",
            "maxSteps": 25,
            "hosts": ["orchestrator"],
        }

    def open(self, seed: int, bug: str | None) -> None:
        day = dt.date(2026, 3, 6)
        self.now = dt.datetime(2026, 3, 6, 12, 0, 0)
        self.t = 1000.0
        self.last_resp = None
        self.stream_was_on_since_offair = False
        self.last_action = None

        o: Any = object.__new__(orch.Orchestrator)
        o.cfg = SimpleNamespace(
            width=1280,
            height=720,
            preview_url="rtmp://preview/test",
            mosque_name="Test",
            sim_start=None,
            face="off",
        )
        o.clock = SimpleNamespace(now=lambda: self.now, speed=1.0)
        o.vad = SimpleNamespace(runs=lambda: (0.0, 0.0), connected=True, last_db=lambda: -40.0)
        o.presence = None
        o.faces = None
        o.diskwatch = None
        o.gabarit = None
        o.program = []
        o.times_data = {}
        o.run_id = "20260306_120000"
        self.enc = _FakeEncoder()
        o.encoder = self.enc
        sessions = [dt.datetime.combine(day, dt.time(12, 30)), dt.datetime.combine(day, dt.time(13, 30))]
        o.machine = Machine(sessions, MachineParams(), pos_fn=o.encoder.position, extras=[{}, {}])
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
        o._custom_scenes = OrderedDict({"custom:pause": Image.new("RGBA", (16, 16), (0, 0, 0, 255))})
        o.machine.custom_known = o._custom_scenes.__contains__
        o.renderer = SimpleNamespace(
            content=lambda sc, moment: Image.new("RGBA", (16, 16), (0, 0, 0, 0)),
            render_overlays=lambda ov: Image.new("RGBA", (16, 16), (0, 0, 0, 0)),
        )
        o.notifier = SimpleNamespace(notify_state=lambda st, m: None)
        o.telemetry = SimpleNamespace(state_changed=lambda a, b: None)
        o.studio_poll = SimpleNamespace(request_end=lambda ts, reason: None)
        o.uploader = SimpleNamespace(envoyer=lambda f: None)
        o._save_sessions = lambda: None
        o.signals = lambda: Signals(now=self.now, t=self.t, voice_run=0.0, silence_run=0.0)
        self.o = o
        self.prev_rev = o.machine.rev

    def choices(self) -> list[dict]:
        return [
            {"weight": 3, "action": {"op": "manual", "cmd": "scene", "arg": "khutba"}},
            {"weight": 2, "action": {"op": "manual", "cmd": "scene", "arg": "avant"}},
            {"weight": 2, "action": {"op": "manual", "cmd": "scene", "arg": "custom:pause"}},
            {"weight": 3, "action": {"op": "manual", "cmd": "start"}},
            {"weight": 3, "action": {"op": "manual", "cmd": "stop"}},
            {"weight": 2, "action": {"op": "manual", "cmd": "pause"}},
            {"weight": 2, "action": {"op": "manual", "cmd": "resume"}},
            {"weight": 2, "action": {"op": "manual", "cmd": "auto"}},
            {"weight": 2, "action": {"op": "manual", "cmd": "cancel"}},
            {"weight": 3, "action": {"op": "signal_lost", "secs": 200.0}},
            {"weight": 2, "action": {"op": "signal_lost", "secs": 10.0}},
            {"weight": 2, "action": {"op": "signal_back"}},
            {"weight": 3, "action": {"op": "tick", "dt_min": 2, "dt_s": 60.0}},
            {"weight": 3, "action": {"op": "tick", "dt_min": 30, "dt_s": 60.0}},
            {"weight": 2, "action": {"op": "poll_status"}},
            {"weight": 2, "action": {"op": "editor", "comp": "studio", "pub": "studio"}},
            {"weight": 2, "action": {"op": "editor", "comp": "server", "pub": None}},
            {"weight": 1, "action": {"op": "editor", "comp": "server", "pub": "obs"}},
        ]

    def act(self, action: dict) -> dict:
        assert self.o is not None
        o = self.o
        self.last_action = action
        self.last_resp = None
        op = action["op"]
        res: dict = {"op": op}
        if op == "manual":
            resp = o.manual(action["cmd"], action.get("arg"))
            self.last_resp = resp
            res["state"] = resp["state"]
            res["rev"] = resp["rev"]
            res["status_rev"] = resp["status"]["rev"]
            if action["cmd"] == "scene" and not o.machine.stream_on:
                self.stream_was_on_since_offair = False
        elif op == "signal_lost":
            assert self.enc is not None
            self.enc.lost_for = float(action["secs"])
            self.enc.lost_wall = self.t
            self.enc.fallback = True
            o._sync()
        elif op == "signal_back":
            assert self.enc is not None
            self.enc.lost_for = None
            self.enc.lost_wall = None
            self.enc.fallback = False
            o._sync()
        elif op == "tick":
            assert self.enc is not None
            self.now += dt.timedelta(minutes=action["dt_min"])
            self.t += float(action["dt_s"])
            self.enc.pos += float(action["dt_s"])
            o.machine.tick(o.signals())
            o._sync()
        elif op == "poll_status":
            st = o.status()
            res["rev"] = st["rev"]
            res["preview_scene"] = st["preview_scene"]
        elif op == "editor":
            self.t += 25.0
            ann = SimpleNamespace(compositing=action["comp"], publisher=action["pub"])
            o._follow_editor(ann, now=self.t)
            o._sync()
        if o.machine.stream_on:
            self.stream_was_on_since_offair = True
        res["machine_state"] = o.machine.state.value
        return res

    def check(self) -> None:
        assert self.o is not None
        o = self.o

        # 1. Command response top-level rev MUST match embedded status.rev
        if self.last_resp is not None:
            top_rev = self.last_resp["rev"]
            st_rev = self.last_resp["status"]["rev"]
            if top_rev != st_rev:
                raise TearAssertError(
                    "fresh_rev_mismatch",
                    f"manual() returned top-level rev={top_rev} != status.rev={st_rev}",
                    st_rev,
                    top_rev,
                )

        # 2. Encoder wanted must match machine.stream_on after sync
        if o.encoder.wanted != o.machine.stream_on:
            raise TearAssertError(
                "encoder_stream_desync",
                f"encoder.wanted={o.encoder.wanted} != machine.stream_on={o.machine.stream_on}",
            )

        # 3. If a live went on air and then stopped, any pre-live offair_scene must be cleared (not left stale)
        if not o.machine.stream_on and self.stream_was_on_since_offair and o.offair_scene is not None:
            raise TearAssertError(
                "stale_offair_scene",
                f"offair_scene={o.offair_scene!r} survived after live went on air and stopped",
                None,
                o.offair_scene,
            )

        # 4. Monotonic rev (without calling status() unnecessarily so we can catch bug #3 first)
        if o.machine.rev < self.prev_rev:
            raise TearAssertError("orch_rev_decreased", f"rev decreased {self.prev_rev} -> {o.machine.rev}")
        self.prev_rev = o.machine.rev

    def snapshot(self) -> dict:
        if self.o is None:
            return {}
        return {
            "state": self.o.machine.state.value,
            "stream_on": self.o.machine.stream_on,
            "offair_scene": self.o.offair_scene,
            "encoder_wanted": self.o.encoder.wanted,
            "compositing": self.o.live_stage.compositing,
            "rev": self.o.machine.rev,
        }

    def close(self) -> None:
        self.o = None


if __name__ == "__main__":
    serve(
        {
            "machine-invariants": MachineModel,
            "orchestrator-invariants": OrchestratorModel,
        }
    )
