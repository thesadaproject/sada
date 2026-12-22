"""The day's plan of the orchestrator: prayer times, programme, live settings, and what is fetched again late."""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
from pathlib import Path

from . import destinations, gabarit_antenne, mawaqit, prayers, runs, screens, source, stream_quality, upload
from . import events as events_mod
from .clock import parse_hhmm
from .i18n import _
from .state import Signals

log = logging.getLogger("sada")

# Back office unreachable at start (default times, no programme): the times and the programme are
# fetched again, with a bounded backoff, so the day does not stay on the fallback until tomorrow.
RETRY_DELAY_S = 30.0
RETRY_MAX_S = 300.0


def backoffice_up(url: str) -> bool:  # pragma: no cover (network)
    """True when the back office answers its /health."""
    from . import httpclient

    return httpclient.is_up(url.rstrip("/") + "/health")


def wait_for_backoffice(url: str, limit_s: float, probe=None, sleep=time.sleep, clock=time.monotonic) -> bool:
    """Wait (bounded) until the back office answers its /health, so the day is not opened on fallbacks.

    True when it answers; False after `limit_s` — then the start goes on, and the background retry
    takes over (see Orchestrator._retry_plan).
    """
    if not url or limit_s <= 0:
        return False

    probe = probe or (lambda: backoffice_up(url))
    end, delay, said = clock() + limit_s, 1.0, False
    while True:
        if probe():
            if said:
                log.info(_("Back office ready"))
            return True
        if clock() >= end:
            log.warning(_("Back office still unreachable after {limit:g} s: start on the caches", limit=limit_s))
            return False
        if not said:
            log.info(_("Waiting for the back office (at most {limit:g} s)", limit=limit_s))
            said = True
        sleep(min(delay, max(0.0, end - clock())))
        delay = min(delay * 2, 10.0)


class DayPlan:
    """What `Orchestrator` knows of the day and of the mosque's settings (it holds the attributes used here)."""

    @property
    def prayer_times(self) -> dict:
        """Today's times ("after Isha" etc.); empty if the source is silent."""
        return prayers.prayer_times(self.times_data or {})

    def _load_times(self) -> list[str]:
        self.times_data = None
        self._times_fallback = False
        if self.cfg.jumua_times_override:
            log.info(_("Times forced by the config: {times}", times=self.cfg.jumua_times_override))
            return list(self.cfg.jumua_times_override)
        try:
            # the back office keeps each mosque's cache; the local file only if it is unreachable
            d = prayers.from_backoffice(self.cfg.backoffice_url, self.cfg.api_port, log=log.info)
            if d is None:
                d = mawaqit.get_jumua(self.cfg.mawaqit_url, self.cfg.mawaqit_cache)
            self.times_data = d
            log.info(
                _(
                    "Times ({name}): jumua={jumua} — origin: {origin}",
                    name=d.get("name"),
                    jumua=d["jumua_list"],
                    origin=d.get("origin"),
                )
            )
            if d["jumua_list"]:
                return d["jumua_list"]
        except Exception as e:
            log.error(_("Prayer times unavailable and no cache: {error}", error=e))
        self._times_fallback = True
        log.warning(_("Fallback: default times 12:30 / 13:30"))
        return ["12:30", "13:30"]

    def day_plan(self, day: dt.date) -> tuple[list[dt.datetime], list[dict]]:
        """(sessions, events) of a day: the jumua times, then the programme, on the same footing."""
        # the khutbas only on Friday; times forced by hand (--times, simulation) apply to any day
        forced = bool(self.cfg.jumua_times_override or self.cfg.sim_start)
        jumua = [parse_hhmm(t, day) for t in self.times] if forced or day.weekday() == 4 else []
        instances = events_mod.instances_on(self.program, day, self.prayer_times)
        return jumua + [i.starts for i in instances], [{} for _ in jumua] + [i.as_event() for i in instances]

    # --- late live config -----------------------------------------------------
    def _read_live_config(self) -> dict:
        """Destinations, video input, screen texts and upload bucket as the back office has them."""
        cfg = self.cfg
        return {
            "rtmp_urls": destinations.from_backoffice(cfg.backoffice_url, cfg.api_port, log=log.info),
            "camera_url": source.from_backoffice(cfg.backoffice_url, cfg.api_port, log=log.info),
            "screen_texts": screens.from_backoffice(cfg.backoffice_url, cfg.api_port, log=log.info),
            "storage": upload.from_backoffice(cfg.backoffice_url, cfg.api_port, log=log.info),
            "quality": stream_quality.from_backoffice(cfg.backoffice_url, cfg.api_port, log=log.info),
        }

    def _apply_live_config(self, live: dict | None):
        """Applies what the back office saved; an empty value keeps the local setting."""
        live = live or {}
        cfg = self.cfg
        if live.get("rtmp_urls"):
            cfg.rtmp_urls = live["rtmp_urls"]
        if live.get("camera_url"):
            cfg.camera_url = live["camera_url"]
            for monitor in (getattr(self, "vad", None), getattr(self, "presence", None), getattr(self, "faces", None)):
                if monitor is not None:
                    monitor.url = cfg.camera_url  # picked up when the monitor's ffmpeg is launched again
        if live.get("quality"):
            if hasattr(self, "encoder"):
                # the renderer and the encoder were built at the previous size: applied at the next start
                log.warning(_("Broadcast quality reached after the start: applied at the next restart"))
            else:
                for k, v in live["quality"].items():
                    setattr(cfg, k, v)
        if live.get("screen_texts"):
            cfg.screen_texts = live["screen_texts"]
        if hasattr(self, "uploader"):
            if live.get("storage"):
                self.uploader = upload.Uploader(live["storage"], log=log.info)
        else:
            self.uploader = upload.Uploader(live.get("storage"), log=log.info)

    def _retry_live_config(self):
        """Back office down at start: fetch the live config in the background until it answers.

        Backoff is bounded (30 s, doubling up to 5 min); one log line when it fails and one
        when it is reached, not one per attempt. Without a back office (no URL, simulation) it
        never runs: the local setting is the config.
        """
        if not self._live_stale:
            return
        if self._live_ready:
            self._live_ready = False
            self._live_stale = False
            self._apply_live_config(self._live_fetched)
            self.gabarit = self.gabarit or gabarit_antenne.depuis_backoffice(
                self.cfg, self.cfg.backoffice_url, self.cfg.api_port, log_fn=log.info
            )
            if self._template_active():
                self.encoder.reload_background = True  # read by the next ffmpeg launch
            log.info(
                _(
                    "Back office reached: {count} destination(s), video input {input}",
                    count=len(self.cfg.rtmp_urls),
                    input=self.cfg.camera_url.split("://")[0],
                )
            )
            return
        if (self._live_thread and self._live_thread.is_alive()) or time.monotonic() < self._live_at:
            return
        self._live_at = time.monotonic() + self._live_delay
        self._live_delay = min(self._live_delay * 2, RETRY_MAX_S)
        self._live_thread = threading.Thread(target=self._fetch_live_config, name="sada-live-config", daemon=True)
        self._live_thread.start()

    def _fetch_live_config(self):
        if not backoffice_up(self.cfg.backoffice_url):
            return  # still down: already said so at start
        self._live_fetched = self._read_live_config()
        self._live_ready = True

    # --- late back office -----------------------------------------------------
    def _roll_day(self, sig: Signals):
        """Midnight: plan the new day at once with what is known, then fetch its times again.

        The process runs for days: without this, the plan of the day it started on would stay.
        """
        day = sig.now.date()
        if day == self._plan_day:
            return
        self.instances = events_mod.instances_on(self.program, day, self.prayer_times)
        sessions, extras = self.day_plan(day)
        played = bool(self.encoder.recordings) or any(r.status != "pending" for r in self.machine.records)
        if played:
            self._save_sessions()  # yesterday's sessions, as they ended, before the plan gives way to today's
        if not self.machine.new_day(sessions, extras, sig):
            return  # a session runs over midnight: retried on the next tick
        self._plan_day = day
        self._rotate_run(sig.now, played)
        log.info(_("Sessions of the day (mosque clock): {times}", times=[s.strftime("%H:%M") for s in sessions]))
        if self.cfg.backoffice_url and not self.cfg.jumua_times_override:
            # today's prayer times (and programme) from the back office: applied by _retry_plan
            self._stale, self._rolled = True, True
            self._retry_delay, self._retry_at = RETRY_DELAY_S, 0.0

    def _rotate_run(self, now: dt.datetime, played: bool) -> None:
        """A new day is a new run (its own `sessions.json`, session numbers from 1, recordings from the first).

        The process runs for weeks (a whole Ramadan: one tarawih night each day). The machine starts each day's plan
        over, so keeping one run would overwrite yesterday's sessions file and give tonight's session the number of
        last night's: the pipeline and the back office address a session by (run, number), so the second night
        would never be imported. A run is only opened when the previous one holds something (or is of another day):
        a quiet day leaves nothing behind. Called with the stream off (the new day only starts when no session is on)."""
        if self.encoder.wanted or not (played or runs.run_date(self.run_id) != now.date().isoformat()):
            return
        self.run_id = runs.new_run_id(now)
        self.run_dir = Path(self.cfg.state_dir) / self.run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.encoder.recordings = []  # the sessions of the new run count their recordings from the first
        self._saved = None
        log.info(_("New day, new run: {run}", run=self.run_id))

    def _retry_plan(self, sig: Signals):
        """Back office down at start: get the times and the programme again, then replan today.

        The fetch runs in a background thread — the live never waits on the network — and its
        result is applied here, under the loop lock. Backoff is bounded (30 s, then 5 min), and
        only the day that was opened on the fallback is retried.
        """
        if not self._stale or sig.now.date() != self._plan_day:
            return
        if self._fetched is not None:
            times, program = self._fetched
            self._fetched = None
            self._apply_plan(times, program, sig)
            return
        if (self._retry_thread and self._retry_thread.is_alive()) or time.monotonic() < self._retry_at:
            return
        self._retry_at = time.monotonic() + self._retry_delay
        self._retry_delay = min(self._retry_delay * 2, RETRY_MAX_S)
        self._retry_thread = threading.Thread(target=self._fetch_plan, name="sada-backoffice", daemon=True)
        self._retry_thread.start()

    def _fetch_plan(self):
        """(times, programme) from the back office, None where it is still unreachable."""
        times = prayers.from_backoffice(self.cfg.backoffice_url, self.cfg.api_port, log=log.info)
        program = events_mod.from_backoffice(self.cfg.backoffice_url, self.cfg.api_port, log=log.info)
        if times is None and program is None:
            delay = max(0.0, self._retry_at - time.monotonic())
            log.info(_("Back office still unreachable: next try in {delay:.0f} s", delay=delay))
            return
        self._fetched = (times, program)

    def _apply_plan(self, times: dict | None, program: list | None, sig: Signals):
        """Times / programme received late: today's sessions are replanned where they stand."""
        if times is not None and times.get("jumua_list"):
            self.times_data, self.times = times, list(times["jumua_list"])
            self._times_fallback = False
            log.info(
                _(
                    "Times ({name}): jumua={jumua} — origin: {origin}",
                    name=times.get("name"),
                    jumua=times["jumua_list"],
                    origin=times.get("origin"),
                )
            )
        if program is not None:
            self.program, self._program_remote = program, True
        self._stale = self._times_fallback or not self._program_remote
        day = sig.now.date()
        self.instances = events_mod.instances_on(self.program, day, self.prayer_times)
        sessions, extras = self.day_plan(day)
        if self._rolled and not any(rec.status != "pending" for rec in self.machine.records):
            # fresh times right after midnight, nothing played yet: the day is planned again whole
            self._rolled = False
            if self.machine.new_day(sessions, extras, sig):
                log.info(
                    _("Sessions of the day (mosque clock): {times}", times=[s.strftime("%H:%M") for s in sessions])
                )
                return
        added = self.machine.replan(sessions, extras, sig)
        log.info(
            _(
                "Back office reached again: {count} session(s) added to today's plan ({times})",
                count=added,
                times=[s.strftime("%H:%M") for s in self.machine.sessions],
            )
        )

    # --- events ---------------------------------------------------------------
    def _next_event(self, now: dt.datetime):
        """Next class, announced on the end screen and during the interlude."""
        classes = [e for e in self.program if e.kind != "tarawih"]  # a prayer is not a class to announce
        found = events_mod.next_instances(classes, now, count=1, days=21, times_for=lambda d: self.prayer_times)
        return found[0] if found else None

    def _fajr_at(self, day: dt.date) -> dt.datetime | None:
        """Fajr adhan of `day` from the day's prayer times (the ones the plan was made with), None if unknown."""
        value = self.prayer_times.get("fajr")
        if not value:
            return None
        try:
            return dt.datetime.combine(day, parse_hhmm(str(value), day).time())
        except ValueError:
            return None
