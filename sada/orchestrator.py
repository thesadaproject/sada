"""Orchestrator: schedule + signals + state machine + encoder + API.

python -m sada.orchestrator --sim-start 12:12 --sim-speed 40
"""

from __future__ import annotations

import datetime as dt
import io
import logging
import signal
import sys
import threading
import time
from pathlib import Path

from . import (
    diskwatch,
    mode,
    notify,
    runs,
    setup_mode,
    source,
    studio_link,
    telemetry,
)
from . import events as events_mod
from .api import make_server
from .captions import draft as captions_draft
from .captions.supervisor import Supervisor as CaptionsSupervisor
from .clock import SimClock, parse_hhmm
from .config import Config
from .encoder import Encoder
from .faces import FaceGate, FaceMonitor, yunet_detector
from .i18n import _
from .orchestrator_cli import parser
from .orchestrator_plan import RETRY_DELAY_S, DayPlan, backoffice_up, wait_for_backoffice
from .orchestrator_setup import Rehearsal
from .presence import MotionGate, PresenceMonitor
from .scenes import SCENES
from .state import CUSTOM_SCENE_PREFIX, STATE_OF_SCENE, Machine, Signals, State
from .vad import VadMonitor

log = logging.getLogger("sada")


def disk_alert_channel(notifier):
    """Where the disk alert goes: to the mosque on its own server; nowhere on a hosted platform, where the disk is the
    operator's (it still reaches the log and the `sada.recording.disk.free` gauge, which is the operator's channel:
    no operator mail or webhook exists to send it to)."""
    return (lambda _text: None) if mode.hosted() else notifier.send


class Orchestrator(DayPlan, Rehearsal):
    """Runs the schedule, holds the state, relays the stream and records it. It never composes the picture: Sada Studio
    does (docs/decisions/0001-the-studio-composes.md)."""

    #: The stream on the relay is a Sada Studio's: it sees the minbar and says so (see `_face_signal`).
    studio_feeds = False
    _signal_lost = False  # the encoder is on the reconnection screen (see `_follow_signal`)
    #: Probe of the recording folder's free space (see diskwatch.py); None where the orchestrator is not fully built.
    diskwatch: diskwatch.DiskWatch | None = None
    #: Scene picked off air from the control room: only the picture shown (Studio, preview), never a live.
    offair_scene: str | None = None

    def __init__(self, cfg: Config):
        self.cfg = cfg
        start = parse_hhmm(cfg.sim_start, dt.date.today()) if cfg.sim_start else None
        self.clock = SimClock(start)
        self.accel = cfg.sim_speed if cfg.sim_start else 1.0
        self.run_id = runs.new_run_id()
        self.run_dir = Path(cfg.state_dir) / self.run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self._setup_logging()
        reached = wait_for_backoffice(cfg.backoffice_url, 0.0 if cfg.sim_start else cfg.backoffice_wait_s)
        # (a wait of 0 s answers False without asking: ask once)
        reached = reached or bool(cfg.backoffice_url and not cfg.sim_start and backoffice_up(cfg.backoffice_url))
        self.times = self._load_times()
        day = self.clock.now().date()
        # today's programme: dars and conferences are added to the khutbas, on the same footing
        # programme of the mosque: kept by the back office, the local file only as fallback
        remote_program = events_mod.from_backoffice(cfg.backoffice_url, cfg.api_port, log=log.info)
        self._program_remote = remote_program is not None
        if remote_program is not None:
            self.program = remote_program
        else:
            self.program, ev_err = events_mod.load(cfg.events_file)
            if ev_err:
                log.warning(ev_err)
        self.instances = events_mod.instances_on(self.program, day, self.prayer_times)
        sessions, extras = self.day_plan(day)
        log.info(_("Sessions of the day (mosque clock): {times}", times=[s.strftime("%H:%M") for s in sessions]))
        for i in self.instances:
            log.info(
                _(
                    "Programme: {label} at {time} — {speaker}",
                    label=i.label,
                    time=i.starts.strftime("%H:%M"),
                    speaker=i.speaker or _("speaker to be confirmed"),
                )
            )
        # Live destinations, video input and screen texts come from the back office when an
        # administrator saved some there; the replays bucket too (read again if it is late).
        self._apply_live_config(
            None if cfg.backoffice_url and not cfg.sim_start and not reached else self._read_live_config()
        )
        self.encoder = Encoder(cfg, self.run_dir, log=log.info)
        self.encoder.source_ready = lambda: source.relay_ready(self.cfg.camera_url)
        self.machine = Machine(sessions, cfg, log=log.info, pos_fn=self.encoder.position, extras=extras)
        # The live stage is the machine and the encoder above; the setup (rehearsal) stage exists only while an
        # operator holds the setup lease (see setup_mode.py).
        self.machine.fajr_at = self._fajr_at
        self.live_stage = setup_mode.Stage(self.machine, self.encoder)
        self.setup = setup_mode.SetupLease()
        self.rehearsal: setup_mode.Stage | None = None
        # A live ordered from the Sada Studio application (manual or scheduled): read from the back office.
        self.studio = studio_link.Follower()
        self.studio_poll = studio_link.Poller(cfg.backoffice_url if not cfg.sim_start else "", cfg.api_port)
        # French captions of the khutba: a separate process, driven from a thread of its own (docs/live-captions.md).
        self.captions = CaptionsSupervisor(
            cfg.backoffice_url if not cfg.sim_start else "",
            cfg.api_port,
            lambda: self.cfg.camera_url,
            draft=lambda: str(self.run_dir / captions_draft.FILE),
        )
        self.notifier = notify.from_config(cfg, log=log.info)
        self._notified_state = None
        # The disk of a hosted platform is the operator's, not the mosque's: no alert goes to the mosque there (the log
        # and the telemetry gauge are the operator's channels); on a mosque's own server the mosque is told.
        self.diskwatch = diskwatch.DiskWatch(cfg, disk_alert_channel(self.notifier), log=log.warning)
        if self.notifier.enabled:
            log.info(_("Notifications to the imam: {destination}", destination=self.notifier.destination))
        else:
            log.info(_("Notifications to the imam: no destination configured (messages in the log)"))
        self.vad = VadMonitor(cfg.camera_url, cfg.vad_aggressiveness, cfg.vad_ratio, log=log.info)
        self.presence = None
        if cfg.presence == "motion":
            gate = MotionGate(
                width=cfg.presence_width,
                height=cfg.presence_height,
                roi=tuple(cfg.presence_roi),
                threshold=cfg.presence_threshold,
                pixel_delta=cfg.presence_pixel_delta,
                hold_s=cfg.presence_hold_s,
            )
            self.presence = PresenceMonitor(cfg.camera_url, gate, fps=cfg.presence_fps, log=log.info)
            log.info(
                _(
                    "Presence: motion in zone {zone} (threshold {threshold:.3f})",
                    zone=tuple(cfg.presence_roi),
                    threshold=cfg.presence_threshold,
                )
            )
        self.faces = None
        if cfg.face == "yunet":
            gate = FaceGate(
                detect=yunet_detector(cfg.face_threshold, (cfg.face_width, cfg.face_height)),
                roi=tuple(cfg.face_roi),
                threshold=cfg.face_threshold,
                hold_s=cfg.face_hold_s,
                min_size=cfg.face_min_size,
            )
            self.faces = FaceMonitor(
                cfg.camera_url, gate, width=cfg.face_width, height=cfg.face_height, fps=cfg.face_fps, log=log.info
            )
            log.info(
                _(
                    "Face: YuNet, zone {zone}, threshold {threshold:.2f}",
                    zone=tuple(cfg.face_roi),
                    threshold=cfg.face_threshold,
                )
            )
        self.lock = threading.RLock()
        self._setup_gate = threading.Lock()  # one setup lease change at a time (see set_setup)
        self._stream_since: float | None = None  # monotonic time the stream started, None while it is off
        self.telemetry = telemetry.start("sada-orchestrator", cfg.mosque_slug)
        self.telemetry.watch_orchestrator(self.telemetry_snapshot)
        # The mosque's own scenes the back office told us about: the machine accepts them, the Studio draws them.
        self._custom_scenes: set[str] = set()
        self.machine.custom_known = self._custom_scenes.__contains__
        self._saved = None
        self._stop = threading.Event()
        self.api = None
        # a day opened on the fallback (back office down) is retried in the background: the live
        # must not wait on the network, but the plan must not stay wrong until tomorrow either.
        self._plan_day = day
        self._rolled = False
        self._stale = bool(cfg.backoffice_url) and (self._times_fallback or not self._program_remote)
        self._retry_delay = RETRY_DELAY_S
        self._retry_at = 0.0
        self._retry_thread: threading.Thread | None = None
        self._fetched: tuple[dict | None, list | None] | None = None
        # Same for the live config (destinations, video input, screen texts, upload bucket, template):
        # read once at start, so a back office that was down leaves the live without any of it.
        self._live_stale = bool(cfg.backoffice_url) and not cfg.sim_start and not reached
        self._live_delay = RETRY_DELAY_S
        self._live_at = 0.0
        self._live_thread: threading.Thread | None = None
        self._live_ready = False
        self._live_fetched: dict | None = None
        if self._live_stale:
            log.warning(
                _(
                    "Back office unreachable at start: live destinations and video input are fetched again every {delay:g} s",
                    delay=RETRY_DELAY_S,
                )
            )
        if self._stale:
            log.warning(
                _(
                    "Back office unreachable at start: the times and the programme are fetched again every {delay:g} s",
                    delay=RETRY_DELAY_S,
                )
            )

    # -------------------------------------------------------------- initialisation
    def _setup_logging(self):
        fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S")
        root = logging.getLogger("sada")
        root.setLevel(logging.INFO)
        for h in (
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(self.run_dir / "orchestrator.log", encoding="utf-8"),
        ):
            h.setFormatter(fmt)
            root.addHandler(h)

    # --- broadcast -----------------------------------------------------------
    def _sync(self):
        """Aligns the live stage on its machine, then the notifications and the stream start/stop."""
        m, enc = self.machine, self.encoder
        if self.diskwatch is not None:
            self.diskwatch.poll()
            enc.disk_critical = self.diskwatch.critical  # read when a recording is opened
        enc.hold = m.state == State.ENDED  # end screen: the stream is about to stop, never relaunch it
        # a live being ended on purpose (end screen) never gets the reconnection screen, and one that is up is cut
        enc.no_fallback = m.state in (State.ENDED, State.DARS_END)
        self._follow_signal(m, enc)
        self._watch_night_end(m)
        if m.state != self._notified_state:
            if self._notified_state is not None:
                self.telemetry.state_changed(self._notified_state.value, m.state.value)
            self._notified_state = m.state
            if notify.should_send(m.state, m, self.clock.now()):
                self.notifier.notify_state(m.state, m)
        if m.stream_on:
            self.offair_scene = None  # a live took over: the scene on air is the machine's
        if m.stream_on and not enc.wanted:
            enc.clean_wanted = not (m.playing is not None and m.playing.kind == "tarawih")
            self._stop_rehearsal()  # the live takes the monitoring copy: the setup steps aside first
            enc.start()
            self._stream_since = time.monotonic()
        elif not m.stream_on and enc.wanted:
            enc.stop()
            self._stream_since = None
            log.info(_("Stream stopped. Recordings: {files}", files=[r for r, _x in enc.recordings]))
            self._envoyer_rediffusions()
        self._save_sessions()
        self._follow_captions(m)

    def _follow_captions(self, m) -> None:
        """Only the khutba is captioned: never a prayer, a class, nor the setup (its own stage)."""
        if self.captions is not None:
            on_air = m.stream_on and m.state == State.KHUTBA
            position = self.encoder.position() if on_air and self.encoder.current_recording() else None
            self.captions.follow(on_air, m.mic_muted, warm=m.state == State.BEFORE, position=position, live=m.stream_on)

    captions: CaptionsSupervisor | None = None
    _tarawih_open = False  # a tarawih / qiyam session is on air (see _watch_night_end)

    def _watch_night_end(self, m) -> None:
        """A night prayer that ended by its own conditions (silence, fajr, stop) is told to the back office, which then
        closes the Studio's slot: the slot of a night has no fixed end, only this (or the fajr, if nobody answers)."""
        if m.fajr_end_pending:
            # any live ended by the fajr guard (a manual one too): the Studio's run or slot is closed, it goes to standby
            m.fajr_end_pending = False
            self._tarawih_open = False
            self.studio_poll.request_end(time.time(), "adhan_du_fajr")
            return
        on = m.live is not None and m.live.kind == "tarawih" and m.live.status == "live"
        if on:
            self._tarawih_open = True
        elif self._tarawih_open:
            self._tarawih_open = False
            self.studio_poll.request_end(time.time(), "fin_de_nuit")

    @staticmethod
    def _grace(m) -> float:
        """How long the live on air may stay on the reconnection screen: depends on what is on air (`grace_s`)."""
        playing = m.playing
        return studio_link.grace_s(playing.kind if playing is not None else None)

    def _follow_signal(self, m, enc) -> None:
        """The input of the live is gone (the encoder sends the reconnection screen): a state change for the readers
        (new `rev`), and the live ends like a normal stop once the grace is over, unless the input came back."""
        lost_for = enc.signal_lost_for()
        if (lost_for is not None) != self._signal_lost:
            self._signal_lost = lost_for is not None
            m.touch()
            if self._signal_lost:
                log.warning(
                    _(
                        "Signal lost: the reconnection screen is on air, the live ends in {grace:g} s unless it comes back",
                        grace=self._grace(m),
                    )
                )
            else:
                log.info(_("Signal back: the live resumes"))
        if lost_for is not None and lost_for >= self._grace(m) and m.stream_on:
            lost_at = enc.lost_wall
            log.info(
                _("Signal lost for {grace:g} s: {msg}", grace=lost_for, msg=m.end_lost(self.signals(), "signal perdu"))
            )
            # the studio's live is closed at the back office too, or the device would believe it is still on air
            self.studio_poll.request_end(lost_at, "signal_perdu")
            self._tarawih_open = False  # already told, with the right reason

    def _envoyer_rediffusions(self):
        """Les fichiers du direct partent en tâche de fond : le moteur n'attend pas le réseau."""
        fichiers = [f for paire in self.encoder.recordings for f in paire if f]
        fil = self.uploader.envoyer(fichiers)
        if fil:
            log.info(_("Upload: {count} file(s) being sent", count=len(fichiers)))

    def _save_sessions(self):
        recs = self.encoder.recordings
        data = {
            "run_id": self.run_id,
            "recordings": [r for r, _ in recs],
            "recordings_clean": [c for _, c in recs],
            "clock_sim": self.cfg.sim_start,
            "sessions": self.machine.sessions_dicts(),
            "mosque": self.cfg.mosque_name,
        }
        if data != self._saved:
            runs.write(self.run_dir, data)
            self._saved = data

    # ------------------------------------------------------------------ API
    def signals(self) -> Signals:
        v, s = self.vad.runs()
        pres = self.presence.present() if self.presence else None
        face_run, face_settled = self._face_signal()
        return Signals(
            now=self.clock.now(),
            t=time.monotonic(),
            voice_run=v,
            silence_run=s,
            presence=pres,
            face_run=face_run,
            face_settled=face_settled,
        )

    def _face_signal(self) -> tuple[float | None, float | None]:
        """(seconds without a face, seconds the same face has been there), None when nothing can tell. When a Sada Studio composes the picture, its
        stream shows the waiting screen, not the camera: only the Studio sees the minbar, and it says what it sees."""
        if self.cfg.face == "off":
            return None, None
        studio = self.studio_feeds
        if studio and (seen := self._studio_face()) is not None:
            return seen
        if self.faces is None:
            return None, None
        # a Studio that says nothing (older version): the camera is in its stream once the session is on air, so the
        # end still works; a face on its waiting screen is a printed one, and starts nothing
        return self.faces.absence_run(), None if studio else self.faces.settled_run()

    def _follow_publisher(self, ann) -> None:
        """Remembers whether a Sada Studio feeds the relay. A silence, or a publisher the back office cannot name (a
        reconnection), changes nothing: only another one that is clearly there does."""
        publisher = getattr(ann, "publisher", None)
        if publisher in ("device", "obs", "regie"):
            self.studio_feeds = publisher == "device"

    def _studio_face(self) -> tuple[float | None, float] | None:
        ann = self.studio_poll.take()
        return ann.face if ann is not None else None

    def _watch_faces(self) -> None:
        """Reads the camera for faces only while the machine needs it; asks the Studio more often while it waits."""
        needed = self.machine.face_needed()
        studio = self.studio_feeds
        if self.faces is not None:
            self.faces.watch(needed and not (studio and self._studio_face() is not None))
        waiting = self.machine.state in (State.BEFORE, State.INTERMISSION)
        self.studio_poll.every = studio_link.WAIT_POLL_S if waiting and studio else studio_link.POLL_S

    def telemetry_snapshot(self) -> telemetry.OrchestratorSnapshot:
        """Numbers only (no title, name or address), read without the lock: a stale value is harmless."""
        since = self._stream_since
        return telemetry.OrchestratorSnapshot(
            state=self.machine.state.value,
            stream_on=self.encoder.wanted,
            stream_live_s=time.monotonic() - since if since is not None else 0.0,
            encoder_alive=self.encoder.alive(),
            encoder_restarts=self.encoder.restarts,
            ingest_connected=self.vad.connected,
            recording_free_bytes=float(self.diskwatch.free)
            if self.diskwatch is not None and self.diskwatch.free is not None
            else -1.0,
        )

    # --- setup mode (rehearsal stage) ---------------------------------------
    def _stage_for(self, setup: bool) -> setup_mode.Stage:
        """Where a command lands. A live on air always takes it (setup never gets in its way); a command
        sent from the setup view lands on the rehearsal stage, and is refused once the setup lapsed, so a
        scene picked there can never start a real stream by accident; any other command is the live's."""
        if self.machine.stream_on or not setup:
            return self.live_stage
        if self.rehearsal is None or not self.setup.active():
            raise setup_mode.SetupInactive(_("setup mode is not active"))
        return self.rehearsal

    def _sync_stage(self, stage: setup_mode.Stage) -> None:
        if stage.rehearsal:
            self._sync_setup()
        else:
            self._sync()

    def _take_offair_scene(self, scene: str, setup: bool) -> bool:
        """A known scene taken while nothing is on air (and not from the setup view): it only becomes the picture
        shown. The state, the encoder and the recording stay as they are. Under `self.lock`."""
        if setup or self.machine.stream_on:
            return False
        sc = str(scene or "").strip().lower()
        if sc.startswith(CUSTOM_SCENE_PREFIX):
            if not self.machine.custom_known(sc):
                return False
        elif sc not in STATE_OF_SCENE:
            return False  # unknown: the machine answers it, changing nothing
        self.offair_scene = sc
        return True

    def manual(self, cmd: str, arg=None, transition: str | None = None, setup: bool = False) -> dict:
        with self.lock:
            st = self._stage_for(setup)
            m = st.machine
            if transition is not None:
                m.set_transition(transition)
            if cmd == "scene" and st is self.live_stage and self._take_offair_scene(arg, setup):
                m.touch()
                msg = _("scene {scene} (off air: picture only)", scene=self.offair_scene)
                return {"message": msg, "state": m.state.value, "transition": m.transition, **self._fresh(st)}
            msg = m.command(cmd, self.signals(), arg)
            self._sync_stage(st)
            return {"message": msg, "state": m.state.value, "transition": m.transition, **self._fresh(st)}

    def _fresh(self, st: setup_mode.Stage) -> dict:
        """What a command answers besides its own fields: the stage's revision and the whole status after it, so
        the caller shows the consequence without asking again (and can order it against its polls by `rev`)."""
        status = self.status()
        return {"rev": st.machine.observe(), "compositing": "studio", "status": status}

    def set_transition(self, mode: str, setup: bool = False) -> dict:
        with self.lock:
            st = self._stage_for(setup)
            m = st.machine
            mode = m.set_transition(mode)
            return {"transition": mode, "state": m.state.value, **self._fresh(st)}

    def set_custom_scene(
        self, scene_id: str, image_bytes: bytes | None, transition: str | None = None, setup: bool = False
    ) -> dict:

        from PIL import Image

        if not isinstance(scene_id, str) or not scene_id.startswith("custom:") or len(scene_id) <= 7:
            raise ValueError(_("unknown scene: {scene}", scene=scene_id))
        with self.lock:
            st = self._stage_for(setup)
            m = st.machine
            if image_bytes:
                try:
                    im = Image.open(io.BytesIO(image_bytes))
                    im.load()
                    self._custom_scenes.add(scene_id)
                except Exception:
                    raise ValueError(_("unreadable image file")) from None
            elif scene_id not in self._custom_scenes:
                raise ValueError(_("unknown scene: {scene}", scene=scene_id))
            if transition is not None:
                m.set_transition(transition)
            if st is self.live_stage and self._take_offair_scene(scene_id, setup):
                m.touch()
                return {
                    "message": _("scene {scene} (off air: picture only)", scene=scene_id),
                    "state": m.state.value,
                    "scene": scene_id,
                    "transition": m.transition,
                    **self._fresh(st),
                }
            msg = m.command("scene", self.signals(), scene_id)
            self._sync_stage(st)
            return {
                "message": msg,
                "state": m.state.value,
                "scene": scene_id,
                "transition": m.transition,
                **self._fresh(st),
            }

    def set_overlay(self, kind: str, data: dict, setup: bool = False) -> dict:
        with self.lock:
            st = self._stage_for(setup)
            overlays = st.machine.set_overlay(kind, data)
            self._sync_stage(st)
            return {"overlays": overlays, "state": st.machine.state.value, **self._fresh(st)}

    def set_mute(self, muted: bool, setup: bool = False) -> dict:
        with self.lock:
            st = self._stage_for(setup)
            st.machine.set_mute(muted)
            self._sync_stage(st)
            return {
                "mic_muted": st.machine.mic_muted,
                "mic": self._mic(st.machine),
                "state": st.machine.state.value,
                **self._fresh(st),
            }

    @staticmethod
    def _mic(m) -> bool:
        """The microphone is open in the state (the scene keeps it, nobody muted it). The Studio applies it."""
        spec = SCENES.get(m.scene or "")
        return bool(spec and spec.mic) and not m.mic_muted

    def _signal_status(self) -> dict:
        """Where the grace stands while the reconnection screen is on air: when the signal was lost (epoch s), when the
        live ends if it does not come back, and what remains (the readers count down from it, free of any clock skew)."""
        lost_for = self.encoder.signal_lost_for() if self._signal_lost else None
        grace = self._grace(self.machine)
        lost = self.encoder.lost_wall if lost_for is not None else None
        if lost_for is None or lost is None:
            return {"signal_lost_since": None, "fallback_until": None, "fallback_remaining_s": None}
        return {
            "signal_lost_since": round(lost, 1),
            "fallback_until": round(lost + grace, 1),
            "fallback_remaining_s": round(max(0.0, grace - lost_for), 1),
        }

    def status(self) -> dict:
        with self.lock:
            st = self.machine.status()
            if self.machine.stream_on:
                self.offair_scene = None  # a live took over: the scene on air is the machine's
            st["preview_scene"] = self.offair_scene
            v, s = self.vad.runs()
            _tok, pos = self.encoder.position()
            face_abs, face_settled = self._face_signal()
            studio_eye = self.studio_feeds and self._studio_face() is not None
            if studio_eye:
                face_here = None if face_abs is None else face_abs <= self.cfg.face_hold_s
            else:
                face_here = self.faces.present() if self.faces else None
            face_score = self.faces.last_score() if self.faces and not studio_eye else None
            st.update(
                {
                    "run_id": self.run_id,
                    "clock": self.clock.now().strftime("%H:%M:%S"),
                    "clock_speed": self.clock.speed,
                    "vad": {"connected": self.vad.connected, "voice_run_s": round(v, 1), "silence_run_s": round(s, 1)},
                    "encoder": {
                        "alive": self.encoder.alive(),
                        "restarts": self.encoder.restarts,
                        "recording": self.encoder.current_recording(),
                        "pos_s": round(pos, 1),
                        "fallback": bool(self.encoder.fallback),
                        "recording_failed": bool(self.encoder.recording_failed),
                    },
                    "disk": self.diskwatch.status() if self.diskwatch is not None else None,
                    **self._signal_status(),
                    "setup": self.setup_status(),
                    "compositing": "studio",
                    "mic": self._mic(self.machine),
                    "mic_muted": self.machine.mic_muted,
                    "audio_level_db": getattr(self.vad, "last_db", lambda: None)(),
                    "presence": (
                        {"mode": "motion", "present": self.presence.present(), "score": self.presence.last_score()}
                        if self.presence
                        else {"mode": "off", "present": None, "score": None}
                    ),
                    "face": (
                        {
                            "mode": "studio" if studio_eye else self.cfg.face,
                            "present": face_here,
                            "absence_s": round(face_abs, 1) if face_abs is not None else None,
                            "score": round(face_score, 2) if face_score is not None else None,
                            "settled_s": round(face_settled or 0.0, 1),
                        }
                        if self.faces or studio_eye
                        else {"mode": "off", "present": None, "absence_s": None, "score": None, "settled_s": 0.0}
                    ),
                }
            )
            return st

    # --- loop --------------------------------------------------------------
    def _target_speed(self) -> float:
        return self.accel if self.machine.clock_only(self.clock.now()) else 1.0

    def run(self):
        cfg = self.cfg
        self.vad.start()
        self.studio_poll.start()
        self.captions.start()
        if self.presence:
            self.presence.start()
        if self.faces:
            self.faces.start()
        self.api = make_server(self, cfg.api_host, cfg.api_port, cfg.api_token)
        log.info(
            _(
                "Control API: http://{host}:{port}/   | initial state {state}",
                host=cfg.api_host,
                port=cfg.api_port,
                state=self.machine.state.value,
            )
        )
        for sig_ in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig_, lambda *a: self._stop.set())
        last_status = 0.0
        while not self._stop.is_set():
            with self.lock:
                want = self._target_speed()
                if want != self.clock.speed:
                    self.clock.set_speed(want)
                    log.info(_("Simulated clock: speed x{speed:g}", speed=want))
                sig = self.signals()
                self.machine.tick(sig)
                self._roll_day(sig)
                self._retry_plan(sig)
                self._retry_live_config()
                ann = self.studio_poll.take()
                if note := self.studio.step(self.machine, sig, ann):
                    log.info(note)
                self._follow_publisher(ann)
                self._watch_faces()
                self._sync()
                self._sync_setup()
            if time.monotonic() - last_status > 30:
                last_status = time.monotonic()
                st = self.status()
                log.info(
                    _(
                        "status: state={state} clock={clock} vad={vad} enc={enc}",
                        state=st["state"],
                        clock=st["clock"],
                        vad=st["vad"],
                        enc=st["encoder"],
                    )
                )
            self._stop.wait(0.5)
        log.info(_("Stop requested"))
        self.shutdown()

    def shutdown(self):
        self.captions.stop()
        self.studio_poll.stop()
        self.vad.stop()
        if self.presence:
            self.presence.stop()
        if self.faces:
            self.faces.stop()
        self._stop_rehearsal(drop=True)
        if self.encoder.wanted:
            self.encoder.stop()
        self._envoyer_rediffusions()
        if self.api:
            self.api.shutdown()
        self._save_sessions()
        self.telemetry.shutdown()


def main(argv=None):
    a = parser().parse_args(argv)
    ov = {k: v for k, v in vars(a).items() if k != "config" and v is not None}
    Orchestrator(Config.load(a.config, **ov)).run()


if __name__ == "__main__":
    main()
