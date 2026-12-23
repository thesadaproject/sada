"""Sada Studio live, seen by the orchestrator.

A live ordered from the Studio application (manual, or a scheduled slot) reaches the relay like an OBS
stream; the orchestrator then does exactly what it does for OBS: relay to the destinations, record, cut the
replay into sessions for the pipeline. This module adds the two things OBS cannot say:

* **what is on air**: a manual live is not in the plan, so the orchestrator opens an off-programme session
  (type and title chosen on the device) and ends it when the device stops it (or when the server says the
  live is over: silent device, revocation, takeover); a scheduled slot is already in the plan, only the type
  and title announced on the device are attached to it;
* **nothing heavy during a live**: the back office is asked every few seconds from a small background
  thread (one tiny JSON); the machine only receives the last answer, under its own lock.

The back office being unreachable never ends a live (no answer = no change).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlencode

from .i18n import _
from .state import SESSION_STATES

log = logging.getLogger("sada")

POLL_S = 5.0
#: While the waiting screen is up: the Studio may say at any moment that the imam is at the minbar.
WAIT_POLL_S = 1.0
#: How long a live whose picture disappeared is kept open on the destinations (on the reconnection screen) before it
#: ends as a normal stop. One constant for the whole product: the orchestrator's grace after a signal loss, and the
#: back office's silence delay for a manual live whose device no longer answers (`studio_plan.MANUAL_SILENCE_S`).
SIGNAL_GRACE_S = 120.0
#: A night prayer (tarawih, qiyam) is long and recited once: a network that falls for a few minutes must not end it.
TARAWIH_GRACE_S = 600.0


def grace_s(kind: str | None) -> float:
    """The grace of a session of this kind: the one place that decides it (orchestrator, back office)."""
    return TARAWIH_GRACE_S if kind == "tarawih" else SIGNAL_GRACE_S


TYPES = ("khutba", "dars", "conference")
PUBLISHERS = ("device", "obs", "regie", "unknown")


def _position(value) -> dict | None:
    """A numeric recitation position, or None: never a text or anything the caller would have to trust."""
    if not isinstance(value, dict):
        return None
    try:
        surah, ayah, word = int(value["surah"]), int(value["ayah"]), int(value["word"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (1 <= surah <= 114 and 1 <= ayah and 1 <= word):
        return None
    return {"surah": surah, "ayah": ayah, "word": word}


def _face(value) -> tuple[float | None, float] | None:
    """What the publishing Studio sees at the minbar, (seconds without a face, seconds the same face has been there);
    None when it says nothing (older Studio, detection off, or news too old). Numbers only."""
    if not isinstance(value, dict):
        return None
    try:
        absent = None if value.get("absence_s") is None else max(0.0, float(value["absence_s"]))
        settled = max(0.0, float(value.get("settled_s") or 0.0))
    except (TypeError, ValueError):
        return None
    return absent, settled


@dataclass(frozen=True)
class Announcement:
    """What the back office says about the studio live: {live, source, type, title, slot_id, publisher}."""

    live: bool = False
    source: str | None = None  # "manual" | "schedule"
    type: str | None = None
    title: str = ""
    slot_id: str | None = None
    # who holds the mosque's relay path right now: "device" (a Sada Studio, which composes its own picture),
    # "obs", "regie", "unknown", or None when nobody publishes (or the back office is too old to say)
    publisher: str | None = None
    publisher_known: bool = False  # False: the back office (or its relay) did not say; keep what was believed
    # the verse being recited right now, as the publishing Studio reports it: {surah, ayah, word} or None.
    # Leftover: the Studio draws the verse, as the rest of the picture (docs/decisions/0001-the-studio-composes.md).
    recitation: dict | None = None
    face: tuple[float | None, float] | None = None  # see `_face`

    @property
    def compositing(self) -> str | None:
        """`studio` when the stream on the relay is a Sada Studio device's (it is composed already), `server`
        otherwise, None when unknown (the caller keeps its current mode)."""
        if not self.publisher_known:
            return None
        return "studio" if self.publisher == "device" else "server"

    @classmethod
    def parse(cls, data: dict) -> Announcement:
        kind = str(data.get("type") or "").strip().lower()
        return cls(
            live=bool(data.get("live")),
            source=data.get("source") if data.get("source") in ("manual", "schedule") else None,
            type=kind if kind in TYPES else None,
            title=" ".join(str(data.get("title") or "").split())[:200],
            slot_id=data.get("slot_id"),
            publisher=data.get("publisher") if data.get("publisher") in PUBLISHERS else None,
            publisher_known="publisher" in data,
            recitation=_position(data.get("recitation")),
            face=_face(data.get("face")),
        )


def fetch(backoffice_url: str, api_port: int, getter: Callable[[str, str], dict] | None = None) -> Announcement | None:
    """The current announcement, or None when the back office does not answer."""
    if not backoffice_url:
        return None
    from .backoffice.internal import fetch_json, token

    url = backoffice_url.rstrip("/") + "/api/v1/internal/studio-live?" + urlencode({"port": api_port or 0})
    try:
        return Announcement.parse((getter or fetch_json)(url, token()) or {})
    except Exception as e:  # noqa: BLE001 — never a reason to touch a live
        log.debug("studio-live unreachable: %s", e)
        return None


def end_live(
    backoffice_url: str,
    api_port: int,
    lost_at: float | None,
    poster: Callable[[str, str, dict], dict] | None = None,
    reason: str = "signal_perdu",
) -> bool:
    """Tells the back office the live ended because its picture never came back, so it closes the studio's manual live
    and stops the running slot (the announcement then reads `live: false` and the device goes back to standby).
    True when the back office took note; any failure is False and never raises (the caller tries again)."""
    if not backoffice_url:
        return False
    from .backoffice.internal import post_json, token

    url = backoffice_url.rstrip("/") + "/api/v1/internal/studio-live/end?" + urlencode({"port": api_port or 0})
    try:
        (poster or post_json)(url, token(), {"lost_at": lost_at, "reason": reason})
        return True
    except Exception as e:  # noqa: BLE001 — never a reason to touch the orchestrator
        log.debug("studio-live/end unreachable: %s", e)
        return False


class Follower:
    """Aligns the machine on the studio announcement. `step` is cheap and pure of any I/O."""

    def __init__(self):
        self.owned = False  # the machine's current session was opened by the studio
        self.slot_on = False  # a scheduled live was ordered at the last look
        self._was_on_air = False  # the machine was in a session at the previous look
        self._ended_here = False  # a session just ended while the announcement still reads "live" (stale)

    @staticmethod
    def _on_air(machine) -> bool:
        return machine.state in SESSION_STATES or machine.adhoc_on_air

    def step(self, machine, sig, ann: Announcement | None) -> str | None:
        """One decision. Returns a log line when something changed (None otherwise)."""
        note = self._step(machine, sig, ann)
        self._was_on_air = self._on_air(machine)  # what this look left on air, compared at the next one
        return note

    def _step(self, machine, sig, ann: Announcement | None) -> str | None:
        # a start undone (a face that was not the imam's) ends nothing: the session is still to come
        ended = self._was_on_air and not self._on_air(machine) and not machine.start_undone
        if ann is None:
            self._ended_here = self._ended_here or ended  # stale until a fresh answer says otherwise
            return None  # silence of the back office: nothing changes
        if ann.live and ended:
            # The machine ended its session (stop from the control room, end of plan) before the back office
            # dropped the live: that announcement is stale, not a new live to open.
            self._ended_here = True
        if not ann.live:
            self._ended_here = False
        elif self._ended_here:
            return None
        if ann.live and ann.source == "manual":
            return self._manual_on(machine, sig, ann)
        if ann.live and ann.source == "schedule":
            self.slot_on = True
            return self._slot_on(machine, sig, ann)
        slot_over, self.slot_on = self.slot_on, False
        if slot_over and not machine.override and machine.live is not None and not machine.adhoc_on_air:
            return _("Studio slot over: {msg}", msg=machine.end_planned(sig, "fin du créneau Studio"))
        return self._off(machine, sig)

    def _manual_on(self, machine, sig, ann: Announcement) -> str | None:
        kind = ann.type or "khutba"
        if machine.adhoc_on_air:
            r = machine.live
            if (r.kind, r.title) != (kind, ann.title):
                r.kind, r.title = kind, ann.title
                return _("Studio live: announcement updated ({kind}, “{title}”)", kind=kind, title=ann.title)
            return None
        if not machine.can_start_adhoc():
            return None  # a planned session is on air: the studio does not take it over
        msg = machine.start_adhoc(sig, kind, ann.title)
        self.owned = True
        return _("Studio live: {msg} (“{title}”)", msg=msg, title=ann.title)

    def _slot_on(self, machine, sig, ann: Announcement) -> str | None:
        """A scheduled slot: the plan plays it from the stream when it knows it, and the announced type and title
        name the replay. A slot the plan does not know (programme edited after the orchestrator started) is
        recorded as an off-programme session: the server's schedule is the truth, nothing is lost."""
        r = machine.live
        if r is None:
            if not machine.can_start_adhoc() or machine.planned_near(sig.now) or machine.waiting_planned(sig.now):
                return None
            machine.start_adhoc(sig, ann.type or "khutba", ann.title)
            self.owned = True
            return _("Studio slot not in the plan: recorded as an extra session (“{title}”)", title=ann.title)
        if r.status != "live" or r.planned.startswith("studio@") or not (ann.type or ann.title):
            return None
        kind = ann.type or r.kind
        if (r.kind, r.title) == (kind, ann.title or r.title):
            return None
        r.kind, r.title = kind, ann.title or r.title
        return _("Studio live: announcement attached to the session ({kind}, “{title}”)", kind=kind, title=r.title)

    def _off(self, machine, sig) -> str | None:
        if self.owned and (machine.adhoc_on_air or machine.manual_live):
            self.owned = False
            return _("Studio live over: {msg}", msg=machine.end_adhoc(sig))
        if not (machine.adhoc_on_air or machine.manual_live):
            self.owned = False
        return None


class Poller:
    """Asks the back office every `POLL_S` seconds in a daemon thread and keeps the last answer."""

    def __init__(self, backoffice_url: str, api_port: int, getter=None, every: float = POLL_S, poster=None):
        self.url, self.port, self.getter, self.every, self.poster = backoffice_url, api_port, getter, every, poster
        self.last: Announcement | None = None
        # Set when the orchestrator ended the live after a signal loss (epoch s of the loss): the back office is told,
        # at each look, until it took note or its announcement no longer says `live` (see `_look`).
        self.end_pending: float | None = None
        self.end_reason = "signal_perdu"  # why: "signal_perdu" (grace over) or "fin_de_nuit" (a night ended normally)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not self.url or self._thread:
            return
        self._thread = threading.Thread(target=self._run, name="sada-studio-link", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def take(self) -> Announcement | None:
        """The last answer (None before the first one, or while the back office is silent)."""
        return self.last

    def request_end(self, lost_at: float | None, reason: str = "signal_perdu") -> None:
        """The live was ended because its signal was lost: the back office is told from the polling thread, never
        from the engine's loop, and again at each look while it has not answered and still announces a live."""
        if self.url:
            self.end_pending = lost_at if lost_at is not None else time.time()
            self.end_reason = reason

    def _look(self) -> Announcement | None:
        ann = fetch(self.url, self.port, self.getter)
        lost_at = self.end_pending
        if lost_at is not None:
            if ann is not None and not ann.live:
                self.end_pending = None  # already over there (stopped by hand meanwhile, silence): nothing to tell
            elif end_live(self.url, self.port, lost_at, self.poster, self.end_reason):
                self.end_pending = None
                log.info(_("Studio live closed at the back office (signal lost)"))
                ann = fetch(self.url, self.port, self.getter)
        return ann

    def _run(self) -> None:
        while not self._stop.is_set():
            self.last = self._look()
            self._stop.wait(self.every)
