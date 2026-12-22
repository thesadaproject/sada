"""Vocabulary of the broadcast state machine: states, scenes, inputs, timings and session records (no behaviour)."""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field, replace
from enum import StrEnum


class State(StrEnum):
    IDLE = "IDLE"  # waiting for the next window
    ARMED = "ARMED"  # T-15 min: we listen, the stream is not started yet
    BEFORE = "BEFORE"  # T-2 min: stream started, "starting soon" screen
    KHUTBA = "KHUTBA"  # camera + sound
    PRAYER = "PRAYER"  # "Prayer in progress" screen, camera and mic off
    INTERMISSION = "INTERMISSION"  # countdown to the next khutba
    ENDED = "ENDED"  # end screen, before the stream stops
    JANAZA = "JANAZA"  # manual mode: dedicated full screen, without camera or banner
    DARS = "DARS"  # dars or conference: camera + event banner
    DARS_END = "DARS_END"  # end screen of a dars (next class), before the stream stops
    TARAWIH = "TARAWIH"  # Ramadan night prayer: sound + fixed full screen, or camera if the mosque chose it
    CUSTOM = "CUSTOM"  # manual mode: custom uploaded slate image (attente, pause, collecte...)
    STOPPED = "STOPPED"  # stream stopped


# scene displayed by state (the visual, rendered by scenes.py); no scene = no stream
SCENE_OF = {
    State.IDLE: None,
    State.ARMED: None,
    State.STOPPED: None,
    State.BEFORE: "avant",
    State.KHUTBA: "khutba",
    State.PRAYER: "priere",
    State.INTERMISSION: "entracte",
    State.ENDED: "termine",
    State.JANAZA: "janaza",
    State.DARS: "dars",
    State.DARS_END: "dars_fin",
    State.TARAWIH: "tarawih",
    State.CUSTOM: "custom",
}
#: Scene of a tarawih whose mosque chose to film it (see Machine.scene); "tarawih" is the audio one.
TARAWIH_VIDEO_SCENE = "tarawih_video"
CUSTOM_SCENE_PREFIX = "custom:"
# a tarawih is never forced by the scene command: only its planned night, in the mosque's mode
STATE_OF_SCENE = {v: k for k, v in SCENE_OF.items() if v and v not in ("tarawih", "custom")}
#: States in which a session is open and broadcast with the mic on.
SESSION_STATES = (State.KHUTBA, State.DARS, State.TARAWIH)
WAITING = (State.IDLE, State.ARMED, State.BEFORE, State.INTERMISSION)

# Values of the “extend” command, in minutes: the engine default, the local API buttons and the
# back-office choices all read this one tuple.
EXTEND_MINUTES = ("5", "15")

# Scenes that can be picked by hand, in display order. Janaza has its own command, which opens the
# form for the name of the deceased. Protocol values only: the front end translates them.
# Tarawih is never picked by hand: a prayer is only broadcast on its planned night, in the mode chosen.
PICKABLE_SCENES = tuple(sc for sc in STATE_OF_SCENE if sc != "janaza")


@dataclass
class Signals:
    now: dt.datetime
    t: float
    voice_run: float = 0.0
    silence_run: float = 0.0
    presence: bool | None = None  # motion at the minbar; None = detection disabled
    face_run: float | None = None  # seconds without a frontal face at the minbar; None = detection unavailable
    face_settled: float | None = None  # seconds the same face has been standing at the minbar (0: nobody);
    # None = detection unavailable


@dataclass
class SessionParams:
    """Timing of one session type: when it may start, and when it ends.

    A khutba is bounded by the prayer that follows it, a dars is not: each type carries its own
    numbers instead of a set of `if kind == "khutba"` ternaries.
    """

    window_after_min: float  # no signal beyond that: session skipped
    max_s: float  # no session lasts longer
    silence_stop_s: float  # prolonged silence => end
    grace_s: float  # grace delay before cutting
    ended_hold_s: float  # end screen, before the stream stops


KHUTBA_TIMING = SessionParams(
    window_after_min=45.0, max_s=3600.0, silence_stop_s=180.0, grace_s=45.0, ended_hold_s=45.0
)
DARS_TIMING = SessionParams(window_after_min=90.0, max_s=7200.0, silence_stop_s=180.0, grace_s=90.0, ended_hold_s=45.0)
# Tarawih: no end screen (the stream stops). No fixed end either: the night ends on a silence longer
# than the pauses between sets of rak'as, with nobody at the front (see Machine._tick_tarawih);
# max_s: no limit (a night of 20 rak'as, a qiyam, can last hours); the mosque's own maximum, when it chose one, replaces
# it. The night ends on a stop, on a silence, on a signal lost for good, or at the fajr adhan (see Machine.fajr_at).
TARAWIH_TIMING = SessionParams(
    window_after_min=60.0, max_s=math.inf, silence_stop_s=360.0, grace_s=90.0, ended_hold_s=0.0
)


@dataclass
class MachineParams:
    # mosque-clock minutes, counted from the session time (T)
    arm_before_min: float = 15.0  # arming: we listen to the voice
    avant_before_min: float = 2.0  # BEFORE scene: stream started
    prayer_min: float = 12.0  # assumed duration of the prayer
    # durations in REAL seconds: the signal is in real time
    voice_start_s: float = 20.0  # sustained voice => start of khutba
    min_session_s: float = 120.0  # no stop before this duration, whatever the session
    # the imam at the minbar (the same face, at the same place, for `face_start_s`) AND a voice for `face_voice_s`
    # => start of the khutba or dars. Neither is enough alone, but together they need far less voice than
    # `voice_start_s`. face_start_s = 0: the face never helps a start.
    face_start_s: float = 4.0
    face_voice_s: float = 3.0
    # The camera works and shows nobody at the minbar, yet a voice goes on: the adhan, or an announcement. Only a voice
    # longer than any adhan starts the session then (an imam the camera cannot see).
    voice_alone_s: float = 180.0
    face_blind_s: float = 60.0  # nothing sees the minbar for this long: only then does the voice alone count as before
    unconfirmed_silence_s: float = 300.0  # started on a few words, then silence this long: undone, whoever is in view
    # face at the minbar: the imam turns his back during the prayer (0 = signal ignored)
    face_absence_s: float = 45.0  # no frontal face for this long ...
    face_silence_ratio: float = 0.5  # ... AND at least this share of FACE_SILENCE_REF_S
    face_silence_ref_s: float = 60.0  # fixed reference, independent of the (longer) khutba threshold: in a
    # noisy room the face is the only signal, so it must not inherit 3 min
    face_return_s: float = 3.0  # face back within this delay: the grace is cancelled
    # khutba cut by mistake: if the voice comes back during the prayer, the SAME session resumes
    prayer_resume_s: float = 20.0  # sustained voice during the prayer (0 = never resume)
    prayer_resume_window_min: float = 10.0  # ... only this long after the prayer screen appeared
    # per session type: a khutba is bounded by the prayer that follows it, a dars is not
    khutba: SessionParams = field(default_factory=lambda: replace(KHUTBA_TIMING))
    dars: SessionParams = field(default_factory=lambda: replace(DARS_TIMING))
    tarawih: SessionParams = field(default_factory=lambda: replace(TARAWIH_TIMING))
    tarawih_min_s: float = 1200.0  # a tarawih night never ends by itself before this
    # Any live still on air this long after the fajr adhan it began before is ended (see Machine._fajr_due): the
    # night is over, nothing planned or manual goes on into the morning. 5 minutes: the times are computed (the plan
    # keeps the ones it was made with, a minute or two off), and a prayer that finishes at the adhan has its last du'a.
    fajr_margin_min: float = 5.0


@dataclass
class SessionRec:
    index: int
    planned: str  # "HH:MM"; "manuel@HH:MM" or "janaza@HH:MM" outside the programme
    status: str = "pending"  # pending | live | done | skipped | janaza
    recording: int | None = None  # number of the recording that contains start_pos / end_pos
    start_pos: float | None = None  # offset (s) in the recording
    end_pos: float | None = None  # offset in `recording`; None when the session ended in another file (legacy view)
    # Where the session ends when it spans several recordings (encoder relaunched, signal lost then back): the
    # recording number and the offset in it. The session covers recordings `recording` .. `end_recording`, whole
    # files in between (see session_media.py). Absent in runs recorded before: the session is in `recording` only.
    end_recording: int | None = None
    end_file_pos: float | None = None
    start_clock: str | None = None
    end_clock: str | None = None
    end_reason: str | None = None
    kind: str = "khutba"  # khutba | dars | conference | tarawih
    title: str = ""
    speaker: str = ""
    series: str = ""
    session_no: int | None = None
    mode: str = ""  # tarawih: audio | video
    max_min: float | None = None  # tarawih: safety cap chosen by the mosque
    after_isha: bool = False  # tarawih: the time right after isha (announcements) may be broadcast
    offset_min: float = 0.0  # tarawih: from the end of isha to the tarawih proper
    silence_end_min: float | None = None  # tarawih: silence that ends the night
    night: int | None = None  # tarawih: night number in the period
    night_date: str | None = None  # tarawih: the evening the night began (a qiyam after midnight: the day before)
    reciters: list[str] = field(default_factory=list)  # tarawih: the night's reciters, in order
    reciter: str | None = None  # tarawih: current reciter, only when known (never guessed)
    reciter_marks: list[dict] = field(default_factory=list)  # tarawih: {"at": s from start, "name"}
    # the verse subtitle drawn on air by Sada Studio: {"at": s from start, "on"}. Clips cut from such a stream
    # already carry it, so the pipeline does not burn a second card over it.
    verse_marks: list[dict] = field(default_factory=list)

    def event(self) -> dict | None:
        """Event carried by the session (None for an ordinary khutba); same shape as EventInstance.as_event()."""
        if self.kind == "khutba":
            return None
        out = {
            "kind": self.kind,
            "title": self.title,
            "speaker": self.speaker,
            "series": self.series,
            "session_no": self.session_no,
        }
        if self.kind == "tarawih":
            out.update(
                mode=self.mode,
                max_min=self.max_min,
                night=self.night,
                reciters=list(self.reciters),
                reciter=self.reciter,
            )
        return out
