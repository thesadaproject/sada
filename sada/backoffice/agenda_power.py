"""The orchestrator's waking hours: awake around the mosque's agenda, asleep the rest of the time.

A mosque's orchestrator only has work when a live is running (or about to), when a Sada Studio is in setup
mode, or when somebody is watching the programme. Left running it costs a container, a relay path and a
GPU-hour bill for nothing; stopped at the wrong moment it would break a live.

This module holds the one decision, `window()`: given the agenda and what else needs the machine, when must
the orchestrator be awake? `apply()` tells the platform (the same wake/sleep hook as setup mode, see
`setup_session.notify_platform`), and `run()` sweeps every mosque every few minutes.

The rule is deliberately one-sided: the machine is woken `LEAD_S` **before** a slot and forgotten only
`RELEASE_S` **after** it ended, and never while a live, a setup lease or a watched programme is open. An
agenda that cannot be read wakes nothing and stops nothing (the work of a live is never lost to a calendar
bug). Everything is off by default (`SADA_AGENDA_POWER=1` turns it on), so an installation that scales its
orchestrators some other way keeps exactly today's behaviour.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

log = logging.getLogger("sada")

ENV = "SADA_AGENDA_POWER"
#: How long before a slot the orchestrator is woken: the time to boot, fetch its configuration, warm the
#: encoder and be composed when the Studio (or the plan) starts pushing.
LEAD_S = 600.0
#: How long after a slot ended the orchestrator may be stopped: a live that overruns, a replay being cut,
#: the back office's grace for a silent device.
RELEASE_S = 900.0
#: How often the sweep looks at the agenda, and how often a wake is repeated while it is still wanted (so a
#: lost hook is not lost for good).
PERIOD_S = 300.0

Sender = Callable[[str, str], bool]


@dataclass(frozen=True)
class Window:
    """When the orchestrator must be awake, as the platform understands it."""

    awake: bool
    until: float | None = None  # epoch: keep it awake at least until then
    reason: str = "idle"  # idle | slot | live | setup

    @property
    def action(self) -> str:
        """The order to send the platform: `wake` when it must be up, `sleep` when it may go down."""
        return "wake" if self.awake else "sleep"


def window(
    now: float,
    slots: Iterable,
    live: bool = False,
    setup_until: float | None = None,
) -> Window:
    """Pure decision: awake around the agenda, and whenever a live or a setup session needs the machine.

    `slots` are the mosque's running or upcoming slots (`studio_plan.upcoming`), `live` says a live is on air
    (a manual one is not in the agenda), `setup_until` is the end of the setup lease held by a Sada Studio.
    """
    if live:
        return Window(True, None, "live")
    if setup_until is not None and setup_until > now:
        return Window(True, setup_until, "setup")
    best: float | None = None
    for slot in slots:
        starts, ends = slot.starts.timestamp(), slot.ends.timestamp()
        if ends + RELEASE_S <= now:
            continue  # over and forgotten
        if starts - LEAD_S <= now:
            with_grace = ends + RELEASE_S
            best = with_grace if best is None else max(best, with_grace)
    if best is not None:
        return Window(True, best, "slot")
    return Window(False, None, "idle")


_sent: dict[str, tuple[str | None, float]] = {}
_lock = threading.Lock()


def _due(slug: str, action: str, now: float) -> bool:
    """True when this order changes what the platform was last told (or a wake is worth repeating)."""
    with _lock:
        last, last_at = _sent.get(slug, (None, 0.0))
        if last == action and (action != "wake" or now - last_at < PERIOD_S):
            return False
        _sent[slug] = (action, now)
        return True


def apply(conn, mosque: dict, sender: Sender, now: float | None = None) -> Window:
    """Looks at one mosque and tells the platform when its orchestrator may sleep or must wake.

    A `sleep` is never sent twice in a row, a `wake` is repeated every `PERIOD_S` until the agenda or the live
    says otherwise: a platform hook that fails once is not a live lost.
    """
    from . import setup_session, studio_plan

    now = time.time() if now is None else now
    slug = mosque["slug"]
    try:
        order, slots = studio_plan.current_order(conn, mosque, now=now)
    except Exception as e:  # noqa: BLE001 — an agenda that cannot be read never stops a live
        log.warning("agenda of %s unreadable, leaving the orchestrator alone: %s", slug, e)
        return Window(True, None, "unknown")
    lease = setup_session.current(conn, mosque["id"], now)
    w = window(
        now,
        slots,
        live=order.command == studio_plan.LIVE,
        setup_until=lease["until"] if lease else None,
    )
    if _due(slug, w.action, now):
        try:
            sender(slug, w.action)
        except Exception as e:  # noqa: BLE001 — the platform hook is never a reason to fail
            log.warning("agenda power %s for %s failed: %s", w.action, slug, e)
    return w


def enabled() -> bool:
    return os.environ.get(ENV, "").strip().lower() in ("1", "true", "yes", "on")


def sweep(db_path, sender: Sender | None = None, now: float | None = None) -> list[Window]:
    """One pass over every mosque that has an orchestrator to start and stop."""
    from sqlalchemy import select

    from . import db, orm, setup_session
    from .models import Mosque

    if sender is None:
        sender = setup_session.notify_platform
    conn = db.connect(db_path)
    try:
        out = []
        for mosque in orm.rows(conn, select(Mosque)):
            if not mosque.get("orchestrator_url"):
                continue  # a mosque without an orchestrator has nothing to start
            try:
                out.append(apply(conn, dict(mosque), sender, now=now))
            except Exception as e:  # noqa: BLE001 — one mosque must not stop the others
                conn.rollback()
                log.warning("agenda power for %s failed: %s", mosque.get("slug"), e)
        return out
    finally:
        conn.close()


def run(db_path, sender: Sender | None = None, period_s: float = PERIOD_S, stop: threading.Event | None = None) -> None:
    """Sweeps until `stop` is set (the back office's background thread)."""
    while stop is None or not stop.is_set():
        try:
            sweep(db_path, sender)
        except Exception as e:  # noqa: BLE001 — a sweep that fails is retried at the next pass
            log.warning("agenda power sweep failed: %s", e)
        if stop is not None:
            stop.wait(period_s)
        else:
            time.sleep(period_s)


def start(db_path, stop: threading.Event) -> threading.Thread | None:
    """Starts the sweep when the installation asked for it (see `ENV`); None when it is off."""
    if not enabled():
        log.info("agenda power is off: the orchestrators run all the time")
        return None
    log.info("agenda power is on: an orchestrator is woken %g min before its lives", LEAD_S / 60)
    t = threading.Thread(target=run, args=(db_path,), kwargs={"stop": stop}, daemon=True, name="agenda-power")
    t.start()
    return t
