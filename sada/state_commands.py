"""Commands of the state machine: what the control room, the local API and Sada Studio can order."""

from __future__ import annotations

import datetime as dt

from .i18n import _
from .overlays import normalize_overlay
from .session_policy import DEFAULT_POLICY, POLICIES
from .state_model import (
    CUSTOM_SCENE_PREFIX,
    EXTEND_MINUTES,
    SESSION_STATES,
    STATE_OF_SCENE,
    WAITING,
    SessionRec,
    Signals,
    State,
)
from .transitions import TRANSITIONS


class MachineCommands:
    """The manual half of `state.Machine` (which holds the attributes used here)."""

    # ----------------------------------------------------------------- commandes
    def command(self, cmd: str, sig: Signals, arg=None) -> str:
        """Manual command. Returns a confirmation message (or an error)."""
        cmd = cmd.lower()
        self.log(_("Manual command: {cmd} {arg}", cmd=cmd, arg=arg if arg is not None else ""))
        fn = self.COMMANDS.get(cmd)
        if fn is None:
            return _("unknown command: {cmd}", cmd=cmd)
        try:
            return fn(self, sig, arg)
        finally:
            self.touch()  # even a refused or idle command: its answer carries a revision newer than any poll before it

    def _start(self, sig, arg):
        was_on = self.stream_on
        pending = self.rec if self.rec is not None and self.rec.status == "pending" else None
        due = (
            pending is not None
            and self.session is not None
            and self.session - dt.timedelta(minutes=self.p.arm_before_min) <= sig.now <= self._window_end()
        )
        self.override = True
        self._unconfirmed_from = None  # chosen by hand: no longer undone
        if pending is not None and not due and not was_on:
            # a planned session is still far (or already past): this start is a live nobody planned, it must not use
            # that session up. It opens its own manual session, in the default (khutba) screen.
            self._adhoc = self._extra("manuel", sig)
            st = State.KHUTBA
        else:
            st = self._entry_state()
        self._go(st, sig, "commande start")
        if not was_on:
            # the start of a planned session (its window is open) is that session, in override; any other start is a
            # live nobody planned: it stays manual until it is stopped
            self.manual_live = not (pending is not None and due and st in SESSION_STATES and self.live is pending)
        sc = self.scene
        return _("stream started, scene {scene} (auto suspended: “auto” to resume)", scene=sc)

    def _stop(self, sig, arg):
        self.override = True
        self.held = False  # already on the end screen picked by hand: "stop" lets it run out
        if self.manual_live:
            self.manual_live = False
            self._adhoc_over = True  # a live nobody planned: the plan, if any is left, goes on after it
        self._go(self._end_state(), sig, "commande stop")
        return _("end screen, then the stream stops")

    # --- sessions ordered from outside the plan (Sada Studio manual live) -------------------
    @property
    def playing(self) -> SessionRec | None:
        """The session on air (planned, manual or off-programme), else the planned one that comes next."""
        return self.live if self.live is not None and self.live.status == "live" else self.rec

    @property
    def adhoc_on_air(self) -> bool:
        return self.live is not None and self.live.status == "live" and self.live.planned.startswith("studio@")

    def can_start_adhoc(self) -> bool:
        """An off-programme session may start unless a session or a janaza is on air or paused."""
        return self.live is None and self.state not in (*SESSION_STATES, State.JANAZA, State.PRAYER)

    def planned_near(self, now: dt.datetime, minutes: float = 10.0) -> bool:
        """The plan itself has a session starting around `now` (it will start it from the stream, as for OBS)."""
        s = self.session
        return (
            s is not None
            and self.rec is not None
            and self.rec.status == "pending"
            and abs((s - now).total_seconds()) <= minutes * 60
        )

    def waiting_planned(self, now: dt.datetime) -> bool:
        """The plan is waiting on air for a session whose window is open: the imam is late, and will start it."""
        s = self.session
        return (
            s is not None
            and self.rec is not None
            and self.rec.status == "pending"
            and self.state in (State.BEFORE, State.INTERMISSION)
            and s <= now <= self._window_end()
        )

    def start_adhoc(self, sig: Signals, kind: str, title: str) -> str:
        """Opens a session that is not in the plan, with its type and title (they name the replay).

        Automatic ends are suspended (`override`): whoever ordered it ends it (`end_adhoc`)."""
        if not self.can_start_adhoc():
            return _("a session is already on air")
        r = SessionRec(len(self.records), f"studio@{sig.now:%H:%M}", kind=kind, title=title)
        self.records.append(r)
        self._adhoc = r
        self.override = True
        self.manual_live = True
        self._go(POLICIES.get(kind, DEFAULT_POLICY).entry, sig, "direct Studio manuel")
        return _("studio live started: {kind}", kind=kind)

    def end_adhoc(self, sig: Signals) -> str:
        """Ends the off-programme session on air: end screen, then the stream stops, the plan goes on."""
        if not (self.adhoc_on_air or self.manual_live):
            return _("no studio live on air")
        kind = self.live.kind if self.live is not None else "khutba"
        self.manual_live = False
        self._adhoc_over = True
        self.override = True
        self._go(State.ENDED if kind == "khutba" else State.DARS_END, sig, "fin du direct Studio")
        return _("end screen, then the stream stops")

    def end_lost(self, sig: Signals, reason: str) -> str:
        """Ends the live whose picture never came back (signal lost for longer than the grace): the session on air is
        closed and the stream stops, like a normal end, but without the end screen — there is no picture to put it on.
        The plan goes on: the sessions still to come stay planned (see `_after_end_screen`)."""
        if not self.stream_on:
            return _("no live on air")
        planned = not self.adhoc_on_air and self.rec is not None and self.live is self.rec
        self.manual_live = False
        self._adhoc_over = True
        self.override = True
        self.paused_from = None
        if self.state not in (State.ENDED, State.DARS_END):
            self._go(self._end_state(), sig, reason)
        if planned:
            # A planned session that was on air is over: the plan moves on to the next one (as after any end of a
            # session), otherwise the next voice would open a bogus "manual" session next to the planned one.
            self._adhoc_over = False
            self.override = False
            self._next_session(sig)
            self._go(State.IDLE if self.session is not None else State.STOPPED, sig, reason)
        else:
            self._after_end_screen(sig, reason)
        self.observe()
        return _("live ended: {reason}", reason=reason)

    def tarawih_countdown(self) -> tuple[dt.datetime, SessionRec] | None:
        """While the interlude waits for a tarawih: when the tarawih proper starts (end of isha + `offset_min`), and its
        record. None when the session coming is not a tarawih."""
        r, s = self.rec, self.session
        if r is None or s is None or r.kind != "tarawih" or r.status != "pending":
            return None
        return s + dt.timedelta(minutes=r.offset_min), r

    def end_planned(self, sig: Signals, reason: str) -> str:
        """Ends the planned session on air the way its own end does (prayer screen for a khutba, end screen
        for a dars), for an end decided outside: the studio slot is over."""
        r = self.live
        if (
            r is None
            or r.status != "live"
            or self.adhoc_on_air
            or self.manual_live
            or self.state not in (State.KHUTBA, State.DARS)
        ):
            return _("no planned session to end")
        if self.state == State.KHUTBA:
            self._go(State.PRAYER, sig, reason)
        else:
            self._go(State.DARS_END, sig, reason)
        return _("session ended: {reason}", reason=reason)

    def _pause(self, sig, arg):
        if self.state == State.PRAYER:
            return _("already paused")
        self.paused_from = self.state  # before _go: the open session stays open during the pause
        self.override = True
        self._go(State.PRAYER, sig, "commande pause")
        return _("paused (Prayer screen)")

    def _resume(self, sig, arg):
        if self.paused_from is None:
            return _("not paused")
        back = self.paused_from
        self._go(back, sig, "commande resume")
        return _("resumed on {state}", state=back.value)

    def _auto(self, sig, arg):
        if self.paused_from is not None:
            self._go(self.paused_from, sig, "commande auto (fin de pause)")
        if self.state == State.JANAZA:  # end of the janaza: the remaining sessions resume automatically
            if self.manual_live:
                after = self._entry_state()  # a live by hand is not ended by "auto": it goes back to its own screen
            else:
                while self.rec is not None and self.rec.status != "pending":
                    self.idx += 1
                after = State.INTERMISSION if self.session else self._end_state()
            self._go(after, sig, "commande auto (fin de janaza)")
        elif self.state in WAITING and not self.manual_live:
            while self.rec is not None and self.rec.status != "pending":
                self.idx += 1
        self.override = False
        self.held = False
        return _("automatic mode resumed")

    def set_transition(self, mode: str) -> str:
        m = str(mode or "").strip().lower()
        if m not in TRANSITIONS:
            raise ValueError(_("unknown transition: {mode}", mode=mode))
        self.transition = m
        self.touch()
        return m

    def _transition(self, sig, arg):
        m = self.set_transition(str(arg or ""))
        return _("transition: {mode}", mode=m)

    def _scene(self, sig, arg):
        sc = str(arg or "").strip().lower()
        if sc.startswith(CUSTOM_SCENE_PREFIX):
            if not self.custom_known(sc):
                return _("unknown scene: {scene}", scene=sc)
            self.custom_scene = sc
            self.override = True
            if self.state != State.CUSTOM:
                self._go(State.CUSTOM, sig, f"commande scène {sc}")
            else:
                self.last_reason = f"commande scène {sc}"
            self.held = True
            return _("scene {scene} (auto suspended)", scene=sc)
        if sc not in STATE_OF_SCENE:
            return _("unknown scene: {scene} (valid: {valid})", scene=sc, valid=sorted(STATE_OF_SCENE))
        self.custom_scene = None
        self.override = True
        self._unconfirmed_from = None  # chosen by hand: no longer undone
        self._go(STATE_OF_SCENE[sc], sig, f"commande scène {sc}")
        self.held = True  # an end screen picked by hand stays on air: only "stop" (or "auto") moves on from it
        return _("scene {scene} (auto suspended)", scene=sc)

    def _extend(self, sig, arg):
        try:
            mins = float(arg or EXTEND_MINUTES[0])
        except ValueError:
            return _("invalid duration: {value} (minutes)", value=arg)
        base = max(self.extend_until_t, sig.t)
        self.extend_until_t = base + mins * 60  # REAL minutes (khutba played in real time)
        return _("extended by {minutes:g} min (no automatic stop before)", minutes=mins)

    def _skip_cmd(self, sig, arg):
        if self.session is None:
            return _("no session to skip")
        self._skip("commande skip")
        nxt = self._next_session(sig)
        self._go(nxt, sig, "commande skip")
        return _("session skipped, state {state}", state=nxt.value)

    def _cancel(self, sig, arg):
        for r in self.records:
            if r.status in ("pending", "live"):
                r.status = "skipped"
                r.end_reason = "annulé"
        self.idx = len(self.sessions)  # ENDED first if the stream is running: nothing left to come from now on
        self.manual_live = False  # cancel is an explicit end
        self.override = False
        self._go(self._end_state(), sig, "live du jour annulé")
        return _("today's live stream cancelled")

    def _tarawih_now(self, sig, arg):
        """Start tonight's tarawih now (the control room saw it begin). Refused when no tarawih is
        planned today: outside the period or broadcast off, the back office sends none."""
        n = len(self.sessions)
        i = next(
            (i for i, r in enumerate(self.records[:n]) if r.kind == "tarawih" and r.status in ("pending", "live")),
            None,
        )
        if i is None:
            return _("no tarawih tonight: outside the period or broadcast off")
        if self.state == State.TARAWIH:
            return _("the tarawih is already on air")
        for r in self.records[self.idx : i]:
            if r.status == "pending":
                r.status, r.end_reason = "skipped", "commande tarawih"
        if self.live is not None:
            self._close(sig, "commande tarawih")
        self.idx = i
        self.paused_from = None
        self.override = False  # the end stays automatic: silence, presence, safety cap
        self._go(State.TARAWIH, sig, "commande tarawih")
        return _("tarawih started by hand, scene {scene}", scene=self.scene)

    def _next_reciter(self, sig, arg):
        """The next reciter of the night takes over: shown on the slate, kept as a chapter."""
        r = self.live
        if self.state != State.TARAWIH or r is None or r.kind != "tarawih":
            return _("no tarawih on air")
        if not r.reciters:
            return _("no reciter listed for tonight")
        i = (r.reciters.index(r.reciter) + 1) % len(r.reciters) if r.reciter in r.reciters else 0
        r.reciter = r.reciters[i]
        r.reciter_marks.append({**self._mark_here(r), "name": r.reciter})
        return _("current reciter: {name}", name=r.reciter)

    def _mark_here(self, r: SessionRec) -> dict:
        """Where the live recording stands in session `r`: {"at": s from its start}."""
        rec, pos = self.pos_fn()
        at = pos - r.start_pos if rec == r.recording and r.start_pos is not None else None
        mark: dict = {"at": round(max(at, 0.0), 1) if at is not None else None}
        if at is None and r.start_pos is not None:
            # the session went on in another recording (relaunch, signal back): the raw position is kept, the back
            # office puts it on the timeline of the assembled recording (see session_media.Media.offsets)
            mark.update(recording=rec, pos=round(pos, 1))
        return mark

    def _note_verse(self) -> None:
        """Remember, in the open session, when the verse subtitle starts or stops being drawn on air."""
        on = bool(self.overlays.get("verse", {}).get("visible"))  # the engine draws it in both modes
        if on == self._verse_on_air:
            return
        self._verse_on_air = on
        if self.live is not None:
            self.live.verse_marks.append({**self._mark_here(self.live), "on": on})

    def set_studio_composes(self, on: bool) -> None:
        self.studio_composes = bool(on)
        self._note_verse()

    def _janaza(self, sig, arg):
        """arg = "name" or "name|note": the record entered in the dashboard (optional fields).

        Nothing is named without the family's consent: an empty field stays empty.
        """
        name, _sep, info = (arg or "").partition("|")
        name, info = name.strip()[:80] or None, info.strip()[:60] or None
        if not name:
            info = None  # a note alone makes no sense without a name
        self.janaza_name, self.janaza_info = name, info
        self.override = True
        self._go(State.JANAZA, sig, "commande janaza")
        return _("Janaza mode (full screen; excluded from the AI pipeline)")

    # Commands accepted by the engine, in dashboard display order. This is the single list of
    # commands: the local API and the back-office derive theirs from this dict.
    COMMANDS = {
        "start": _start,
        "pause": _pause,
        "resume": _resume,
        "auto": _auto,
        "extend": _extend,
        "skip": _skip_cmd,
        "scene": _scene,
        "transition": _transition,
        "janaza": _janaza,
        "tarawih": _tarawih_now,
        "next_reciter": _next_reciter,
        "stop": _stop,
        "cancel": _cancel,
    }

    def set_overlay(self, kind: str, data: dict) -> dict:
        """Update one overlay independently of the active scene and automatic mode."""
        updated = normalize_overlay(kind, data, self.overlays.get(kind))
        self.overlays[kind] = updated
        self._note_verse()
        self.touch()
        state = "on" if updated.get("visible") else "off"
        self.log(_("Overlay {kind}: {state}", kind=kind, state=state))
        return {k: dict(v) for k, v in self.overlays.items()}
