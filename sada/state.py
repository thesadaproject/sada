"""Broadcast state machine (pure: no I/O, fully testable).

ARMED → BEFORE → KHUTBA → PRAYER → INTERMISSION → KHUTBA (2) → ENDED  (then STOPPED: stream stopped)

Inputs at each tick:
  now          "mosque" time (simulated clock)                -> time windows
  t            real monotonic time in seconds                 -> signal durations
  voice_run    real seconds of continuous voice               -> VAD
  silence_run  real seconds of continuous silence             -> VAD
  presence     True/False, or None if detection is disabled
  face_settled real seconds the same face has been standing at the minbar -> start of the session

The automatic proposes, the human disposes: any manual scene command suspends
the automatic (override) until the "auto" command.

The stream is broadcast exactly when the state has a scene (SCENE_OF). The KHUTBA state always has an open
session (the planned session if it is waiting, otherwise a manual session); the JANAZA state, a janaza session.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
from collections.abc import Callable
from dataclasses import asdict

from .i18n import _
from .overlays import OVERLAY_KINDS, default_overlays, normalize_overlay
from .session_policy import DEFAULT_POLICY, POLICIES, SessionPolicy
from .state_commands import MachineCommands
from .state_model import (
    CUSTOM_SCENE_PREFIX,
    EXTEND_MINUTES,
    PICKABLE_SCENES,
    SCENE_OF,
    SESSION_STATES,
    STATE_OF_SCENE,
    TARAWIH_TIMING,
    TARAWIH_VIDEO_SCENE,
    MachineParams,
    SessionParams,
    SessionRec,
    Signals,
    State,
)
from .state_ticks import MachineTicks
from .transitions import DEFAULT_TRANSITION

# The rest of the code imports the whole state machine from here.
__all__ = [
    "CUSTOM_SCENE_PREFIX",
    "EXTEND_MINUTES",
    "OVERLAY_KINDS",
    "PICKABLE_SCENES",
    "SCENE_OF",
    "SESSION_STATES",
    "STATE_OF_SCENE",
    "TARAWIH_TIMING",
    "TARAWIH_VIDEO_SCENE",
    "Machine",
    "MachineParams",
    "SessionParams",
    "SessionRec",
    "Signals",
    "State",
    "default_overlays",
    "normalize_overlay",
]


class _RevClock:
    """Process-wide monotonic revision of the live state (`Machine.rev`).

    One sequence for every machine of the process (the live one and the rehearsal one), so a client that
    switches between the two never sees the number go back. It starts from the wall clock in milliseconds:
    an orchestrator restarted later hands out larger numbers than the one it replaces, so a client that kept
    the last `rev` it saw does not ignore the new process. A clock set back never makes it decrease.
    """

    def __init__(self, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._last = 0

    def next(self) -> int:
        with self._lock:
            self._last = max(self._last + 1, int(self._clock() * 1000))
            return self._last


REV_CLOCK = _RevClock()


def _rows(sessions: list[dt.datetime], extras: list[dict] | None) -> list[tuple[dt.datetime, dict]]:
    """(start, event) pairs of a day, sorted: `extras` follows `sessions` before sorting."""
    if extras is not None and len(extras) != len(sessions):
        raise ValueError(
            _(
                "extras ({extras}) and sessions ({sessions}) must have the same length",
                extras=len(extras),
                sessions=len(sessions),
            )
        )
    return sorted(zip(sessions, extras or [{} for _ in sessions], strict=True), key=lambda row: row[0])


class Machine(MachineCommands, MachineTicks):
    def __init__(
        self,
        sessions: list[dt.datetime] | None = None,
        params: MachineParams | None = None,
        log: Callable[[str], None] | None = None,
        pos_fn: Callable[[], tuple[int, float]] | None = None,
        extras: list[dict] | None = None,
    ):
        """pos_fn() -> (recording number, position in s): where the live recording stands.

        `extras` follows `sessions` (same order before sorting): event of each session (shape
        `EventInstance.as_event()`, `{}` for an ordinary khutba). No parallel list: the session
        type is in its event.
        """
        self.p = params or MachineParams()
        rows = _rows(sessions or [], extras)
        self.sessions = [s for s, _m in rows]
        self.idx = 0
        self.state = State.IDLE
        self.override = False
        # the screen on air was picked by hand (scene command): it stays, even an end screen, until the next order
        self.held = False
        self.log = log or (lambda m: None)
        self.pos_fn = pos_fn or (lambda: (0, 0.0))
        # one record per session, same order: records[i] describes sessions[i]
        self.records = [self._rec_of(s, m, i) for i, (s, m) in enumerate(rows)]
        self.live: SessionRec | None = None  # open session (khutba or janaza)
        self.entered_t = 0.0
        self.entered_now: dt.datetime | None = None
        self.grace_until: float | None = None
        self.grace_reason: str | None = None
        self.extend_until_t: float = 0.0
        self.janaza_name: str | None = None  # janaza record: name of the deceased and note (family consent)
        self.janaza_info: str | None = None
        self.paused_from: State | None = None
        self.cut: tuple[SessionRec | None, State] | tuple[None, None] = (None, None)  # session cut by the prayer
        self.last_reason = ""
        # A session started on a face and its first words, until a sustained voice confirms it: the screen it was
        # opened from. The start is undone (not ended) if the face leaves before that (see `_tick_unconfirmed`).
        self._unconfirmed_from: State | None = None
        self._minbar_seen_t: float | None = None  # last moment something could see the minbar (None: never)
        self.start_undone = False  # the last session start was undone: it is still to come
        self._adhoc: SessionRec | None = None  # off-programme session about to open (see start_adhoc)
        self._adhoc_over = False  # the off-programme session just ended: its end screen hands back to the plan
        self.overlays: dict[str, dict] = default_overlays()
        # Sada Studio composes the picture (set by the orchestrator): only then is the verse overlay drawn on air.
        self.studio_composes = False
        self._verse_on_air = False
        self.transition: str = DEFAULT_TRANSITION
        self.custom_scene: str | None = None
        # Which `custom:<slug>` scenes have an image the engine holds; set by the orchestrator. Nothing is known
        # by default: a custom scene without an image would show a stale picture.
        self.custom_known: Callable[[str], bool] = lambda scene: False
        self.mic_muted: bool = False
        # A live started by hand (`start` with nothing planned to start, or a Studio manual live) is manual until it is
        # stopped on purpose: "auto", the end of the plan, silence, presence, the end of a slot never end it (see
        # `_tick_manual`). Not the same as a planned session put in `override` by picking a scene.
        self.manual_live = False
        # Fajr adhan of a calendar day (set by the orchestrator from the day's prayer times): a night prayer in
        # progress ends there, whatever else is going on. None where it is not known.
        self.fajr_at: Callable[[dt.date], dt.datetime | None] = lambda day: None
        self._on_since: dt.datetime | None = None  # mosque clock when the stream went on (None while it is off)
        self.fajr_end_pending = (
            False  # the last live was ended by the fajr guard: the orchestrator tells the back office
        )
        # Revision of what `status()` shows: grows at every change (command, overlay, mute, automatic switch...).
        self.rev_clock: _RevClock = REV_CLOCK
        self.rev: int = self.rev_clock.next()
        self._seen: str | None = self._fingerprint()

    # ------------------------------------------------------------------ helpers
    def _rec_of(self, start: dt.datetime, meta: dict, index: int) -> SessionRec:
        """Record of a planned session; `meta` is the event carried ({} for an ordinary khutba)."""
        return SessionRec(
            index,
            start.strftime("%H:%M"),
            kind=meta.get("kind") or "khutba",
            title=meta.get("title", ""),
            speaker=meta.get("speaker", ""),
            series=meta.get("series", ""),
            session_no=meta.get("session_no"),
            mode=meta.get("mode") or "",
            max_min=meta.get("max_min"),
            after_isha=bool(meta.get("after_isha")),
            offset_min=float(meta.get("offset_min") or 0.0),
            silence_end_min=meta.get("silence_end_min"),
            night=meta.get("night"),
            night_date=meta.get("night_date"),
            reciters=list(meta.get("reciters") or []),
            # a lone reciter is known; with several, nobody is shown until the control room says who
            reciter=(meta.get("reciters") or [None])[0] if len(meta.get("reciters") or []) == 1 else None,
        )

    @property
    def scene(self) -> str | None:
        """Scene of the state; a tarawih is filmed only when its mosque chose `video` explicitly."""
        if self.state == State.CUSTOM:
            return self.custom_scene
        if self.state == State.TARAWIH and self.rec is not None and self.rec.mode == "video":
            return TARAWIH_VIDEO_SCENE
        return SCENE_OF[self.state]

    def set_mute(self, muted: bool) -> bool:
        if not isinstance(muted, bool):
            raise ValueError(_("muted must be a boolean"))
        self.mic_muted = muted
        self.touch()
        return self.mic_muted

    # ------------------------------------------------------------------ revision
    def _fingerprint(self) -> str:
        return json.dumps(self._status_body(), sort_keys=True, default=str)

    def touch(self) -> int:
        """A mutation happened (a command, even one that changed nothing visible): a new revision."""
        self.rev = self.rev_clock.next()
        self._seen = self._fingerprint()
        return self.rev

    def observe(self) -> int:
        """New revision if the visible state changed since the last one (automatic switches, changes made from
        outside the commands, e.g. the studio link renaming the session on air)."""
        fp = self._fingerprint()
        if fp != self._seen:
            self.rev = self.rev_clock.next()
            self._seen = fp
        return self.rev

    @property
    def stream_on(self) -> bool:
        return self.scene is not None

    @property
    def session(self) -> dt.datetime | None:
        """Time of the planned session in progress or upcoming."""
        return self.sessions[self.idx] if self.idx < len(self.sessions) else None

    @property
    def rec(self) -> SessionRec | None:
        return self.records[self.idx] if self.idx < len(self.sessions) else None

    def _go(self, new: State, sig: Signals, reason: str) -> None:
        old = self.state
        if old == new:
            return
        if new in (State.IDLE, State.STOPPED):
            self.manual_live = False  # the stream is off: nothing manual left
        self.state = new
        self._on_since = (self._on_since or sig.now) if self.stream_on else None
        self.held = False
        self.entered_t = sig.t
        self.entered_now = sig.now
        self.grace_until = None
        self.last_reason = reason
        self._unconfirmed_from = None
        if new in SESSION_STATES:
            self.start_undone = False
        if new != State.PRAYER:
            self.paused_from = None
            self.cut = (None, None)
        if new != State.CUSTOM and self.paused_from is None:
            self.custom_scene = None
        if old == State.JANAZA and self.paused_from is None:
            self.janaza_name = self.janaza_info = None
        if (
            old in (State.KHUTBA, State.DARS)
            and new == State.PRAYER
            and self.paused_from is None
            and reason in ("silence prolongé", "minbar sans visage de face")
        ):
            self.cut = (self.live, old)  # doubtful end: the session can resume (see PRAYER)
        if self.live and new not in (*SESSION_STATES, State.JANAZA) and self.paused_from is None:
            self._close(sig, reason)  # the open session stops as soon as we leave its screen (except pause)
        if new in SESSION_STATES and not (self.live and self.live.status == "live"):
            if self._adhoc is not None:
                r, self._adhoc = self._adhoc, None
            else:
                r = self.rec if self.rec and self.rec.status == "pending" else self._extra("manuel", sig)
            r.status = "live"
            self._open(r, sig)
        if new == State.STOPPED:  # the day is over: nothing left to come
            for r in self.records:
                if r.status == "pending":
                    r.status, r.end_reason = "skipped", reason
            self.idx = len(self.sessions)
        if new == State.JANAZA and not (self.live and self.live.status == "janaza"):
            # the Janaza produces NO derived content (runs.produces_content)
            r = self._extra("janaza", sig)
            r.status = "janaza"
            self._open(r, sig)
        self.log(
            _(
                "STATE {old} → {new}  ({reason})  [clock {now}]",
                old=old.value,
                new=new.value,
                reason=reason,
                now=f"{sig.now:%H:%M:%S}",
            )
        )

    def _extra(self, kind: str, sig: Signals) -> SessionRec:
        """Off-programme session, started by hand: it is a khutba (the Janaza is marked by its status)."""
        r = SessionRec(len(self.records), f"{kind}@{sig.now:%H:%M}")
        self.records.append(r)
        return r

    def _open(self, r: SessionRec, sig: Signals) -> None:
        if self.live is not None:
            self._close(sig, f"remplacée par {r.planned}")
        r.recording, r.start_pos = self.pos_fn()
        r.start_clock = f"{sig.now:%H:%M:%S}"
        self.live = r
        if self._verse_on_air:
            r.verse_marks.append({"at": 0.0, "on": True})

    def _close(self, sig: Signals, reason: str) -> None:
        r = self.live
        if r is None:
            return
        if r.status == "live":
            r.status = "done"
        rec, pos = self.pos_fn()
        # encoder relaunched during the session: the end is in another file (`end_recording`); `end_pos` keeps its
        # legacy meaning (None = "first file to its end") for what reads it without knowing the range
        r.end_pos = pos if rec == r.recording else None
        r.end_recording, r.end_file_pos = rec, pos
        r.end_clock = f"{sig.now:%H:%M:%S}"
        r.end_reason = reason
        self.live = None

    def _skip(self, why: str) -> None:
        r = self.rec
        if r and r.status == "pending":
            r.status = "skipped"
            r.end_reason = why
            self.log(_("Session {planned} skipped: {why}", planned=r.planned, why=why))

    @property
    def kind(self) -> str:
        """Type of the planned session in progress (khutba, dars, conference)."""
        return self.rec.kind if self.rec else "khutba"

    @property
    def policy(self) -> SessionPolicy:
        """Rules of the planned session in progress (or of the next one), from its kind."""
        return POLICIES.get(self.kind, DEFAULT_POLICY)

    def _entry_state(self) -> State:
        """Entry state of a session: KHUTBA, TARAWIH, or DARS for a dars / a conference."""
        return self.policy.entry

    def _timing_of(self, kind: str) -> SessionParams:
        return POLICIES.get(kind, DEFAULT_POLICY).base(self.p)

    def timing(self) -> SessionParams:
        """Timing of the session in progress (or of the next one); a tarawih ends at its mosque's maximum."""
        return self.policy.timing(self.p, self.rec)

    def _window_end(self) -> dt.datetime:
        assert self.session is not None
        return self.session + dt.timedelta(minutes=self.policy.window_after_min(self.p, self.rec))

    def _next_session(self, sig: Signals) -> State:
        """Move on to the next planned session (skipping those whose window is closed) -> waiting state.

        A session that did not happen (prayer displayed by hand before it) remains the next one."""
        while self.session is not None:
            if self.rec is not None and self.rec.status != "pending":
                self.idx += 1
            elif sig.now > self._window_end():
                self._skip("fenêtre dépassée")
                self.idx += 1
            else:
                break
        if self.session is None:
            return self._end_state()
        return State.INTERMISSION if self.stream_on else State.IDLE

    def _after_tarawih(self, sig: Signals) -> State:
        """Where a finished tarawih leads: the next session if any, otherwise the stream stops."""
        nxt = self._next_session(sig)
        return State.STOPPED if nxt == State.ENDED else nxt

    def _end_state(self) -> State:
        """End of the live: Terminé screen if the stream is running, STOPPED directly otherwise."""
        return State.ENDED if self.stream_on else State.STOPPED

    def _voice_ok(self, sig: Signals) -> bool:
        return sig.voice_run >= self.p.voice_start_s

    def _voice_starts(self, sig: Signals) -> bool:
        """A voice alone starts a planned session: soon when nothing can see the minbar, late when a camera does.

        A camera that goes silent for a moment (a reconnection, a missed answer) changes nothing: the voice heard may be
        an adhan it was seeing nobody say."""
        seen = self._minbar_seen_t
        sees = self.p.face_start_s > 0 and seen is not None and sig.t - seen < self.p.face_blind_s
        return sig.voice_run >= (max(self.p.voice_alone_s, self.p.voice_start_s) if sees else self.p.voice_start_s)

    def _face_ok(self, sig: Signals) -> bool:
        """The imam is at the minbar and has begun to speak, close enough to the time. A face alone starts nothing.

        A voice already heard before they took place may be somebody else's (the end of the adhan): it must then go on
        with them there for as long as a voice needs without a camera."""
        s, need = self.session, self.p.face_start_s
        settled = sig.face_settled or 0.0
        if s is None or need <= 0 or settled < need or sig.voice_run < self.p.face_voice_s:
            return False
        if sig.voice_run > settled and settled < self.p.voice_start_s:
            return False
        return sig.now >= s - dt.timedelta(minutes=self.p.avant_before_min)

    def face_needed(self) -> bool:
        """Does anything depend on the face now? Otherwise the camera is not even read."""
        if self.state == State.PRAYER:  # the khutba may resume, and the wait that follows must not begin blind
            return self.cut[0] is not None or self.idx + 1 < len(self.sessions)
        return self.state in (State.BEFORE, State.INTERMISSION, *SESSION_STATES)

    def _undo_start(self, sig: Signals) -> None:
        """The session opened on somebody who was not the imam (a microphone test): it goes back to the sessions to come."""
        r, back = self.live, self._unconfirmed_from or State.BEFORE
        if r is None:
            return
        r.status = "pending"
        r.recording = r.start_pos = r.start_clock = None
        r.verse_marks = []
        self.live = None
        self._go(back, sig, "visage reparti sans parole soutenue : retour à l'attente")
        self.start_undone = True

    def clock_only(self, now: dt.datetime) -> bool:
        """True if only the clock can move the machine forward (no signal expected): the simulated clock may speed up."""
        s, p = self.session, self.p
        if self.override or s is None:
            return False
        if self.state == State.IDLE or (self.state == State.PRAYER and self.paused_from is None):
            return True
        if self.state == State.ARMED:
            return now < s - dt.timedelta(minutes=p.avant_before_min)
        if self.state == State.INTERMISSION:
            return now < s - dt.timedelta(minutes=p.arm_before_min)
        return False

    # ------------------------------------------------------------------- replan
    def engaged(self) -> bool:
        """A session is open or about to be: the plan must not be swapped under it."""
        return (
            self.live is not None
            or self.manual_live
            or self.state
            in (
                State.ARMED,
                State.BEFORE,
                State.INTERMISSION,
                *SESSION_STATES,
                State.PRAYER,
            )
        )

    def new_day(self, sessions: list[dt.datetime], extras: list[dict] | None, sig: Signals) -> bool:
        """The date changed: yesterday's plan gives way to today's. False (retry later) while engaged."""
        if self.engaged() or self.paused_from is not None:
            return False
        rows = _rows(sessions, extras)
        self.sessions = [s for s, _m in rows]
        self.records = [self._rec_of(s, m, i) for i, (s, m) in enumerate(rows)]
        self.idx = 0
        self.live, self.cut = None, (None, None)
        self.janaza_name = self.janaza_info = None
        self.grace_until, self.grace_reason, self.extend_until_t = None, None, 0.0
        self.override = False
        if self.state != State.IDLE:
            self._go(State.IDLE, sig, "nouveau jour")
        self.log(_("New day: {count} session(s) planned", count=len(self.sessions)))
        return True

    def replan(self, sessions: list[dt.datetime], extras: list[dict] | None = None, sig: Signals | None = None) -> int:
        """Replace the sessions still to come (real timetable or programme known only late).

        The day opened on default times because the back office was unreachable: as soon as it
        answers, the sessions that had not started yet give way to the real ones. Sessions already
        played (or skipped) and the one in progress are kept as they are. Returns how many
        sessions were added.
        """
        if sig is None:
            raise ValueError(_("replan needs the current signals"))
        rows = _rows(sessions, extras)
        n = len(self.sessions)  # records of the planned sessions come first, off-programme ones after
        engaged = self.engaged()
        keep = min(self.idx + 1 if engaged else self.idx, n)
        seen = {(s, r.kind) for s, r in zip(self.sessions[:n], self.records[:n], strict=True)}
        fresh: list[tuple[dt.datetime, dict]] = []
        for s, meta in rows:
            kind = meta.get("kind") or "khutba"
            late = self._timing_of(kind).window_after_min
            if (s, kind) in seen or s <= sig.now - dt.timedelta(minutes=late):
                continue  # already planned, or its window is closed: nothing left to play
            seen.add((s, kind))
            fresh.append((s, meta))
        if not fresh:
            return 0
        kept = list(zip(self.sessions[:keep], self.records[:keep], strict=True))
        added = [(s, self._rec_of(s, meta, 0)) for s, meta in fresh]
        out = sorted(kept + added, key=lambda row: row[0])
        self.sessions = [s for s, _r in out]
        self.records = [r for _s, r in out] + self.records[n:]  # off-programme sessions stay last
        self.idx = next(i for i, (_s, r) in enumerate(out) if r.status == "pending")
        for i, r in enumerate(self.records):
            r.index = i  # records[i] describes sessions[i]
        if self.state in (State.ENDED, State.STOPPED) and not self.override:
            self._go(State.IDLE, sig, "programme reçu : nouvelles sessions")
        self.log(_("Timetable replaced: {count} session(s) added", count=len(fresh)))
        return len(fresh)

    # ------------------------------------------------------------------- statut
    def status(self) -> dict:
        """What the screens show, with its revision (`rev`): grows at every change of the rest."""
        self.observe()
        return {**self._status_body(), "rev": self.rev}

    def _status_body(self) -> dict:
        s = self.session
        playing = self.playing
        return {
            "state": self.state.value,
            "scene": self.scene,
            "override": self.override,
            "paused": self.paused_from is not None,
            "stream_on": self.stream_on,
            "manual_live": self.manual_live,
            "next_session": s.strftime("%H:%M") if s else None,
            "last_reason": self.last_reason,
            "janaza_name": self.janaza_name,
            "janaza_info": self.janaza_info,
            "kind": self.kind,
            "event": self.rec.event() if self.rec else None,
            # event of the session on air (else of the next one): what the dars / tarawih slates show
            "playing_event": playing.event() if playing is not None else None,
            "sessions": self.sessions_dicts(),
            "overlays": {k: dict(v) for k, v in self.overlays.items()},
            "transition": self.transition,
            "mic_muted": self.mic_muted,
        }

    def sessions_dicts(self) -> list[dict]:
        return [asdict(r) for r in self.records]
