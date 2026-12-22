"""Rules of each kind of planned session: entry state, timing, window, and how the machine waits for it."""

from __future__ import annotations

import datetime as dt
from dataclasses import replace
from typing import TYPE_CHECKING

from .state_model import MachineParams, SessionParams, SessionRec, Signals, State

if TYPE_CHECKING:
    from .state import Machine


class SessionPolicy:
    """Rules that depend on the kind of the planned session: entry state, timing, window.

    Chosen once per session from its kind (`POLICIES`), so the machine never branches on
    `kind == "..."`. This base is the dars / conference policy, also used for any unknown kind.
    """

    entry = State.DARS  # state a session of this kind starts in

    def base(self, p: MachineParams) -> SessionParams:
        """Configured timing of the kind (replan reads it for sessions that have no record yet)."""
        return p.dars

    def timing(self, p: MachineParams, rec: SessionRec | None) -> SessionParams:
        return self.base(p)

    def window_after_min(self, p: MachineParams, rec: SessionRec | None) -> float:
        return self.timing(p, rec).window_after_min

    def wait(self, m: Machine, sig: Signals, s: dt.datetime) -> None:
        """One tick in a waiting state (IDLE, ARMED, BEFORE, INTERMISSION) before session `s`."""
        m._WAIT_TICK[m.state](m, sig, s)


class KhutbaPolicy(SessionPolicy):
    entry = State.KHUTBA

    def base(self, p: MachineParams) -> SessionParams:
        return p.khutba


class TarawihPolicy(SessionPolicy):
    entry = State.TARAWIH

    def base(self, p: MachineParams) -> SessionParams:
        return p.tarawih

    def timing(self, p: MachineParams, rec: SessionRec | None) -> SessionParams:
        """A tarawih ends at its mosque's maximum."""
        t = self.base(p)
        if rec is not None and rec.max_min:
            t = replace(t, max_s=float(rec.max_min) * 60)
        return t

    def window_after_min(self, p: MachineParams, rec: SessionRec | None) -> float:
        late = super().window_after_min(p, rec)
        if rec is not None:
            late += rec.offset_min  # counted from the tarawih proper, not from the end of isha
        return late

    def wait(self, m: Machine, sig: Signals, s: dt.datetime) -> None:
        m._wait_tarawih(sig, s)


#: Policy of each session kind; any other kind (dars, conference...) follows `DEFAULT_POLICY`.
DEFAULT_POLICY = SessionPolicy()
POLICIES: dict[str, SessionPolicy] = {"khutba": KhutbaPolicy(), "tarawih": TarawihPolicy()}
