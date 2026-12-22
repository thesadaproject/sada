"""Automatic switches of the state machine: what each state does at every tick."""

from __future__ import annotations

import datetime as dt

from .i18n import _
from .state_model import Signals, State


class MachineTicks:
    """The automatic half of `state.Machine` (which holds the attributes used here)."""

    # --------------------------------------------------------------------- tick
    def _tick_manual(self, sig: Signals) -> None:
        """A live started by hand: nothing automatic ends it, whatever the mode. In automatic mode only, a planned session
        whose window opens takes over in the same stream: the manual session is closed and the machine waits for it as
        for any session (INTERMISSION), without any cut."""
        if self.override or self.held:
            return
        s = self.session
        if s is None or self.rec is None or self.rec.status != "pending":
            return
        if sig.now >= s - dt.timedelta(minutes=self.p.arm_before_min):
            self.manual_live = False
            self.log(_("planned session at {time}: the plan takes over the live", time=f"{s:%H:%M}"))
            self._go(State.INTERMISSION, sig, "session planifiée : le planning reprend la main")

    def _fajr_due(self, sig: Signals) -> bool:
        """The live on air began before the fajr adhan of this calendar day and `fajr_margin_min` have passed since it:
        the night is over. A live that began after the fajr belongs to the day; no known fajr: nothing."""
        if not self.stream_on or self._on_since is None or self.state in (State.ENDED, State.DARS_END):
            return False
        fajr = self.fajr_at(sig.now.date())
        if fajr is None:
            return False
        return self._on_since < fajr and sig.now >= fajr + dt.timedelta(minutes=self.p.fajr_margin_min)

    def tick(self, sig: Signals) -> None:
        if sig.face_settled is not None:
            self._minbar_seen_t = sig.t
        if self._fajr_due(sig):
            # the natural guard of every live, a manual one in override or a pause included: the same clean end as a
            # stop that nobody has to ask for (the plan, if any is left, goes on)
            self.log(_("fajr adhan passed: the live ends"))
            self.end_lost(sig, "adhan du fajr")
            self.fajr_end_pending = True
            self.observe()
            return
        if self.manual_live and self.stream_on:
            self._tick_manual(sig)
            self.observe()
            return
        handler = self._TICK.get(self.state)
        if handler is None:
            return  # JANAZA (manual only) and STOPPED: nothing moves by itself
        if self.override and (self.held or self.state not in self._TICK_IN_OVERRIDE):
            return
        handler(self, sig)
        self.observe()  # an automatic switch is a mutation like any other

    def _tick_ended(self, sig: Signals) -> None:
        if sig.t - self.entered_t >= self.p.khutba.ended_hold_s:
            self._after_end_screen(sig, "écran Terminé affiché, arrêt du stream")

    def _tick_dars_end(self, sig: Signals) -> None:
        if sig.t - self.entered_t >= self.p.dars.ended_hold_s:
            self._after_end_screen(sig, "écran de fin du dars affiché, arrêt du stream")

    def _after_end_screen(self, sig: Signals, reason: str) -> None:
        """Leaves an end screen: the day is over (STOPPED), except after an off-programme session, which
        hands back to the plan: the sessions still to come stay planned (the stream just stops)."""
        if self._adhoc_over:
            self._adhoc_over = False
            while self.rec is not None and self.rec.status != "pending":
                self.idx += 1
            if self.session is not None:
                self.override = False
                self._go(State.IDLE, sig, reason + " (programme conservé)")
                return
        self._adhoc_over = False
        self._go(State.STOPPED, sig, reason)

    def _tick_waiting(self, sig: Signals) -> None:
        """IDLE, ARMED, BEFORE, INTERMISSION: the kind's policy drives the wait for the session."""
        s = self.session
        if s is None:
            self._go(self._end_state(), sig, "plus aucune session")
            return
        self.policy.wait(self, sig, s)

    def _wait_idle(self, sig: Signals, s: dt.datetime) -> None:
        if sig.now >= s - dt.timedelta(minutes=self.p.arm_before_min):
            self._go(State.ARMED, sig, f"fenêtre armée pour {s:%H:%M}")

    def _window_closed(self, sig: Signals) -> bool:
        """Past the window of the session without any signal: skip it and move on."""
        if sig.now <= self._window_end():
            return False
        self._skip("aucun signal dans la fenêtre")
        nxt = self._next_session(sig)
        self._go(nxt, sig, "session suivante" if self.session else "plus aucune session")
        return True

    def _wait_armed(self, sig: Signals, s: dt.datetime) -> None:
        if self._window_closed(sig):
            return
        if self._voice_starts(sig) and sig.now >= s:
            self._go(State.BEFORE, sig, "démarrage anticipé : voix détectée")
            self._go(self._entry_state(), sig, f"voix {sig.voice_run:.0f}s (horaire)")
        elif self._voice_ok(sig):
            self._go(State.BEFORE, sig, "démarrage anticipé : voix détectée")
        elif sig.now >= s - dt.timedelta(minutes=self.p.avant_before_min):
            self._go(State.BEFORE, sig, f"T-{self.p.avant_before_min:g} min : stream lancé")

    def _wait_before(self, sig: Signals, s: dt.datetime) -> None:
        if self._window_closed(sig):
            return
        if self._voice_starts(sig) and sig.now >= s:
            self._go(self._entry_state(), sig, f"voix {sig.voice_run:.0f}s (horaire)")
        elif self._face_ok(sig):
            self._start_on_face(sig)

    def _start_on_face(self, sig: Signals) -> None:
        """The imam is at the minbar and speaks: the camera is shown now, a sustained voice confirms it later."""
        back = self.state
        self._go(
            self._entry_state(), sig, f"imam au minbar : visage {sig.face_settled:.0f}s et voix {sig.voice_run:.0f}s"
        )
        self._unconfirmed_from = back

    def _wait_intermission(self, sig: Signals, s: dt.datetime) -> None:
        if self._window_closed(sig):
            return
        if sig.now >= s and self._voice_starts(sig):
            self._go(self._entry_state(), sig, "voix (2e session)")
        elif self._face_ok(sig):
            self._start_on_face(sig)

    def _tick_khutba(self, sig: Signals) -> None:
        self._tick_session(sig, end=State.PRAYER, face_ends=True)

    def _tick_dars(self, sig: Signals) -> None:
        # a dars is not ended by the face: the imam turns his back in prayer
        self._tick_session(sig, end=State.DARS_END, face_ends=False)

    def _tick_session(self, sig: Signals, end: State, face_ends: bool) -> None:
        """KHUTBA / DARS: end on the maximum duration, or on silence (and, for a khutba, an empty
        minbar) followed by a grace delay. `end` is the screen shown on leaving."""
        timing = self.timing()
        max_s, silence_s, grace_s = timing.max_s, timing.silence_stop_s, timing.grace_s
        elapsed = sig.t - self.entered_t
        if elapsed >= max_s and sig.t >= self.extend_until_t:
            self._go(end, sig, "durée maximale")
            return
        if sig.t < self.extend_until_t:
            self.grace_until = None
            return
        if self._unconfirmed_from is not None:
            self._tick_unconfirmed(sig, silence_s)
            return
        # silence alone concludes nothing (a full room is never silent):
        # we need silence AND a minbar empty of any frontal face
        face_gone = (
            face_ends
            and sig.face_run is not None
            and self.p.face_absence_s > 0
            and sig.face_run >= self.p.face_absence_s
            and sig.silence_run >= self.p.face_silence_ref_s * self.p.face_silence_ratio
        )
        if self.grace_until is None:
            if sig.silence_run >= silence_s and elapsed >= self.p.min_session_s:
                self.grace_until = sig.t + grace_s
                self.grace_reason = "silence prolongé"
                self.log(_("silence {silence:.0f}s: grace delay {grace:.0f}s", silence=sig.silence_run, grace=grace_s))
            elif face_gone and elapsed >= self.p.min_session_s:
                self.grace_until = sig.t + grace_s
                self.grace_reason = "minbar sans visage de face"
                self.log(
                    _(
                        "no frontal face for {absent:.0f}s: grace delay {grace:.0f}s",
                        absent=sig.face_run,
                        grace=grace_s,
                    )
                )
        else:
            face_back = face_ends and sig.face_run is not None and sig.face_run <= self.p.face_return_s
            if sig.voice_run >= 2.0 or face_back:
                self.grace_until = None
                self.log(_("voice or face back during the grace period: carrying on"))
            elif sig.t >= self.grace_until:
                self._go(end, sig, self.grace_reason or "silence prolongé")

    def _tick_unconfirmed(self, sig: Signals, silence_s: float) -> None:
        """A session started on a face and a few words. Ending it would show the prayer screen and use the session
        up: if it was somebody testing the microphone, it is undone and the wait resumes."""
        gone_s = self.p.face_absence_s or silence_s
        # a voice while the minbar is empty is not the imam's: the adhan after a microphone test
        nobody = sig.face_run is not None and sig.face_run > self.p.face_return_s
        if self._voice_ok(sig) and (not nobody or self._voice_starts(sig)):
            self._unconfirmed_from = None
            return
        waited = sig.t - self.entered_t
        if sig.face_run is None:  # the camera says nothing any more: only the silence is left to judge
            gone = min(waited, sig.silence_run) >= silence_s
        else:
            gone = min(waited, sig.face_run) >= gone_s
        if gone or min(waited, sig.silence_run) >= self.p.unconfirmed_silence_s:
            self._undo_start(sig)

    def _tick_prayer(self, sig: Signals) -> None:
        if self.paused_from is not None:
            return
        if self._resume_cut_session(sig):
            return
        if sig.now >= self.entered_now + dt.timedelta(minutes=self.p.prayer_min):
            self.cut = (None, None)
            self._go(self._next_session(sig), sig, "fin de la prière (durée prévue)")

    def _wait_tarawih(self, sig: Signals, s: dt.datetime) -> None:
        """Before a tarawih night. `s` is the estimated end of isha: nothing is on air earlier, so isha itself is
        never broadcast. From there the live is on air, continuously: the pause until the tarawih proper
        (`offset_min` later) is shown on the interlude screen with a countdown, and the tarawih follows in the same
        stream. The night (its session, hence its import) only begins with the tarawih: the pause is in no session.
        If the mosque broadcasts the time after isha (announcements, appeals for donations), sustained voice starts
        the night at once; otherwise only from the tarawih proper, on sustained voice. A prayer at a fixed hour
        (qiyam) has no such pause: it only listens from its hour."""
        r = self.rec
        assert r is not None
        if self._window_closed(sig):
            return
        if sig.now < s:
            return  # isha in progress: never armed, never broadcast
        start_at = s + dt.timedelta(minutes=r.offset_min)
        if self.state in (State.IDLE, State.ARMED) and start_at > s:
            self._go(State.INTERMISSION, sig, f"isha terminée ({s:%H:%M}) : attente des tarawih à l'antenne")
        elif self.state == State.IDLE:
            self._go(State.ARMED, sig, f"isha terminée ({s:%H:%M}) : écoute des tarawih")
        if self._voice_ok(sig) and (r.after_isha or sig.now >= start_at):
            why = "voix après l'isha" if sig.now < start_at else "voix (tarawih)"
            self._go(State.TARAWIH, sig, f"{why} {sig.voice_run:.0f}s")

    def _tick_tarawih(self, sig: Signals) -> None:
        """End of a tarawih night: no fixed end. The pauses between sets of rak'as (a few minutes
        of silence, people seated) must not end it, so the end needs a silence longer than a pause
        (`silence_end_min`), nobody at the front (presence, frontal face) and a minimum length.
        A silence twice as long ends it even if someone is still there. Grace delay as for a
        dars: the voice coming back cancels it. The maximum duration is only a safety cap."""
        timing = self.timing()
        r = self.live or self.rec
        elapsed = sig.t - self.entered_t
        if elapsed >= timing.max_s and sig.t >= self.extend_until_t:
            self._go(self._after_tarawih(sig), sig, "durée maximale (sécurité)")
            return
        if sig.t < self.extend_until_t:
            self.grace_until = None
            return
        need = float(r.silence_end_min) * 60 if r is not None and r.silence_end_min else timing.silence_stop_s
        someone = sig.presence is True or (
            sig.face_run is not None and self.p.face_absence_s > 0 and sig.face_run < self.p.face_absence_s
        )
        very_long = sig.silence_run >= 2 * need
        if self.grace_until is None:
            if elapsed >= self.p.tarawih_min_s and sig.silence_run >= need and (very_long or not someone):
                self.grace_until = sig.t + timing.grace_s
                self.grace_reason = "silence prolongé"
                self.log(
                    _("silence {silence:.0f}s: grace delay {grace:.0f}s", silence=sig.silence_run, grace=timing.grace_s)
                )
        elif sig.voice_run >= 2.0 or (someone and not very_long):
            self.grace_until = None
            self.log(_("voice or face back during the grace period: carrying on"))
        elif sig.t >= self.grace_until:
            self._go(self._after_tarawih(sig), sig, self.grace_reason or "silence prolongé")

    def _resume_cut_session(self, sig: Signals) -> bool:
        """The prayer was displayed on a mistaken end (short silence): the voice comes back, so the
        SAME khutba resumes instead of leaving a four-minute session behind."""
        rec, from_state = self.cut
        if rec is None or from_state is None or self.p.prayer_resume_s <= 0:
            return False
        if sig.voice_run < self.p.prayer_resume_s:
            return False
        if sig.t - self.entered_t > self.p.prayer_resume_window_min * 60:
            return False
        # reopened before _go, which would otherwise start a fresh session
        rec.status, rec.end_pos, rec.end_clock, rec.end_reason = "live", None, None, None
        rec.end_recording = rec.end_file_pos = None
        self.live, self.cut = rec, (None, None)
        self.log(
            _(
                "voice back during the prayer ({voice:.0f}s): session {planned} continues",
                voice=sig.voice_run,
                planned=rec.planned,
            )
        )
        self._go(from_state, sig, "voix reprise : la khutba continue")
        return True

    # State -> handler of one tick, in the style of COMMANDS. States absent from the table (JANAZA,
    # STOPPED) never move by themselves; all but the end screens stand still under a manual override.
    _TICK = {
        State.IDLE: _tick_waiting,
        State.ARMED: _tick_waiting,
        State.BEFORE: _tick_waiting,
        State.INTERMISSION: _tick_waiting,
        State.KHUTBA: _tick_khutba,
        State.DARS: _tick_dars,
        State.TARAWIH: _tick_tarawih,
        State.PRAYER: _tick_prayer,
        State.ENDED: _tick_ended,
        State.DARS_END: _tick_dars_end,
    }
    _TICK_IN_OVERRIDE = (State.ENDED, State.DARS_END)  # the exit from the end screen is always active
    # Waiting states: what each one does before session `s` (see SessionPolicy.wait).
    _WAIT_TICK = {
        State.IDLE: _wait_idle,
        State.ARMED: _wait_armed,
        State.BEFORE: _wait_before,
        State.INTERMISSION: _wait_intermission,
    }
