"""Setup mode of the orchestrator: the lease, and the rehearsal stage it opens (see setup_mode.py)."""

from __future__ import annotations

import logging
from dataclasses import replace

from . import setup_mode
from .encoder import Encoder, setup_zmq_port
from .i18n import _
from .state import Machine

log = logging.getLogger("sada")


class Rehearsal:
    """The setup half of `Orchestrator` (which holds the attributes used here)."""

    def set_setup(self, on: bool, ttl=None, compositing: str | None = None) -> dict:
        """Takes, renews or releases the setup lease. Opening wakes nothing by itself (the process is already
        running when this is called); it prepares the rehearsal stage, which starts once a scene is shown.

        Stopping an encoder waits for ffmpeg (seconds): that happens outside `self.lock`, so the engine's loop and
        the other commands are not held. `_setup_gate` serialises lease changes, so a new stage is never built (same
        ports, same folder) while the previous encoder is still going down.

        `compositing`: "studio" when the lease is a Sada Studio device's, which composes the picture itself (the
        rehearsal then only relays); None keeps what the previous call said."""
        with self._setup_gate:
            if not on:
                with self.lock:
                    if self.setup.close():
                        log.info(_("Setup mode: ended"))
                    old = self._detach_rehearsal()
                self._stop_stage(old)
                with self.lock:
                    return self.setup_status()
            if not self.cfg.preview_url:
                raise ValueError(_("setup mode needs the monitoring copy (SADA_PREVIEW_URL)"))
            with self.lock:
                if compositing is not None:
                    self._setup_compositing = setup_mode.compositing_of(compositing)
                    self._set_compositing(self.rehearsal, self._setup_compositing)
                fresh = self.setup.open(setup_mode.clamp_ttl(ttl))
                rebuild = fresh or self.rehearsal is None
                old = self._detach_rehearsal() if rebuild else None
            if rebuild:
                self._stop_stage(old)
                stage = self._build_rehearsal()
                with self.lock:
                    if self.setup.active():  # the lease may have been released meanwhile
                        self._install_rehearsal(stage)
                        log.info(_("Setup mode: started"))
            with self.lock:
                return self.setup_status()

    def _build_rehearsal(self) -> setup_mode.Stage:
        """A fresh rehearsal stage: its own machine (the day's plan, for the texts), encoder and folders."""
        cfg = replace(self.cfg, rtmp_urls=[], record_clean=False, zmq_port=setup_zmq_port(self.cfg))
        run_dir = self.run_dir / "setup"
        run_dir.mkdir(parents=True, exist_ok=True)
        enc = Encoder(cfg, run_dir, log=log.info, rehearsal=True)
        enc.reload_background = self._template_active()
        enc.prepare(self.renderer.background())
        sessions, extras = self.day_plan(self.clock.now().date())
        machine = Machine(sessions, cfg, log=log.info, extras=extras)
        machine.custom_known = self._custom_scenes.__contains__
        machine.idx = min(self.machine.idx, len(machine.sessions))
        machine.transition = self.machine.transition
        return setup_mode.Stage(machine, enc, rehearsal=True, compositing=self._setup_compositing)

    def _install_rehearsal(self, stage: setup_mode.Stage) -> None:
        """Makes the stage current (under `self.lock`) and aligns it; nothing slow happens here."""
        self.rehearsal = stage
        if not self.machine.stream_on:
            stage.machine.command("scene", self.signals(), setup_mode.FIRST_SCENE)
        self._sync_setup()

    def _detach_rehearsal(self) -> setup_mode.Stage | None:
        """Forgets the current stage (under `self.lock`) and hands it back, to be stopped outside the lock."""
        st, self.rehearsal = self.rehearsal, None
        return st

    @staticmethod
    def _stop_stage(st: setup_mode.Stage | None) -> None:
        """Stops a stage's encoder (the monitoring copy goes away with it): slow, never under `self.lock`."""
        if st is not None and st.encoder.wanted:
            st.encoder.stop()

    def _stop_rehearsal(self, drop: bool = False) -> None:
        """Stops the rehearsal encoder (the monitoring copy goes away with it); `drop` forgets the stage."""
        st = self.rehearsal
        if st is None:
            return
        self._stop_stage(st)
        st.shown_key = None
        if drop:
            self.rehearsal = None

    def _sync_setup(self) -> None:
        """One pass on the rehearsal stage: lapsed lease, live taking over, scene on screen, encoder on/off."""
        st = self.rehearsal
        if st is None:
            return
        if not self.setup.active():
            log.info(_("Setup mode: lease lapsed, rehearsal stopped"))
            self._stop_rehearsal(drop=True)
            return
        if self.machine.stream_on:
            self._stop_rehearsal()  # a real live is on air: the monitoring copy is its own
            return
        if st.machine.scene is None:
            # The stage was opened while a live was still on air (its end screen): no scene was set then, and
            # nothing else would ever set one, so the monitoring copy would never be published.
            st.machine.command("scene", self.signals(), setup_mode.FIRST_SCENE)
        self._show(st)
        if st.machine.stream_on and not st.encoder.wanted:
            st.encoder.start()
        elif not st.machine.stream_on and st.encoder.wanted:
            st.encoder.stop()

    def setup_status(self) -> dict:
        """The setup block of the status: lease, who has the monitoring copy, and the rehearsal stage's picture."""
        st = self.rehearsal
        active = self.setup.active()
        out = {
            "active": active,
            "remaining_s": round(self.setup.remaining(), 1),
            "available": bool(self.cfg.preview_url),
            "live": bool(self.machine.stream_on),
            "rehearsing": bool(active and st is not None and st.encoder.wanted and not self.machine.stream_on),
        }
        if active and st is not None:
            m = st.machine
            out.update(
                {
                    "state": m.state.value,
                    "scene": m.scene,
                    "override": m.override,
                    "transition": m.transition,
                    "overlays": {k: dict(v) for k, v in m.overlays.items()},
                    "mic_muted": m.mic_muted,
                    "janaza_name": m.janaza_name,
                    "janaza_info": m.janaza_info,
                    "playing_event": m.playing.event() if m.playing is not None else None,
                    "encoder_alive": st.encoder.alive(),
                    "rev": m.observe(),
                    "compositing": st.compositing,
                }
            )
        return out
