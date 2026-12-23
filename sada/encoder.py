"""Continuous encoder: ONE single ffmpeg produces the RTMP stream + the MKV recording + the CLEAN recording.

[source] -> size/fps of the live -> x264 -> tee (RTMP | live_*.mkv);  [sound] -> aac.
The picture and the sound go through as they arrive. NOTHING is drawn over them and the sound is never cut: Sada
Studio composes the picture (docs/decisions/0001-the-studio-composes.md). Do not add a layer or a mute here.

Clean output (live_*_clean.mkv): the source video as received (copy of stream 0:v if clean_copy, otherwise x264 crf 18
from the scaled picture) + the same audio. Same process, same start: the time positions
of live_*.mkv and live_*_clean.mkv are aligned (clips are cut from the clean file at the live positions).
The ffmpeg process is never restarted while its source is well: the stream is not interrupted.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from . import signal_screen, source
from .i18n import _

_X264_PRESETS = (
    "ultrafast",
    "superfast",
    "veryfast",
    "faster",
    "fast",
    "medium",
    "slow",
    "slower",
    "veryslow",
)


def bufsize(video_bitrate: str) -> str:
    """Rate-control buffer: 5000k as it always was, or twice the bit rate when that is more (1080p)."""
    digits = "".join(ch for ch in video_bitrate if ch.isdigit())
    kbps = int(digits) if digits and video_bitrate.strip().lower().endswith("k") else 0
    return f"{max(5000, 2 * kbps)}k"


def x264_preset() -> str:
    """Live x264 preset, overridable via SADA_X264_PRESET (default ultrafast: CPU-bound server)."""
    value = os.environ.get("SADA_X264_PRESET", "").strip().lower()
    return value if value in _X264_PRESETS else "ultrafast"


PREVIEW_UDP = "udp://127.0.0.1:23456"

# tee muxer message when one output (destination or recording) was dropped for good
SLAVE_FAILED = re.compile(r"Slave muxer #(\d+) failed")

# an ffmpeg younger than this may still be opening its source; one that produced nothing for this long is stuck
STUCK_GRACE_S = 20.0

# Relaunch delay after a failed ffmpeg start: doubles from BACKOFF_MIN_S up to BACKOFF_MAX_S, reset once the
# source answers (a source that is not published yet must not produce a relaunch storm).
BACKOFF_MIN_S = 1.0
BACKOFF_MAX_S = 30.0

# Longest wait for the relay to publish the input path before ffmpeg is launched anyway (a probe that lies
# must not keep a live off the air).
SOURCE_WAIT_MAX_S = 60.0


# Signal loss. Once the relay no longer publishes the input of a live that had one, the encoder moves to a second
# ffmpeg that sends the reconnection screen (a still picture and silence, see `Encoder.fallback_cmd`) so the
# destinations keep a stream and the live stays open on the platforms. How long that may last is the orchestrator's
# decision (`studio_link.SIGNAL_GRACE_S`); the encoder only reports since when the signal is gone.
#
# FALLBACK_AFTER_S is deliberately longer than the studio link's poll (`studio_link.POLL_S`): a live that is stopped on
# purpose stops its stream too, and the orchestrator only learns it from the next poll. Within that window the
# voluntary stop wins (`Encoder.no_fallback`) and the reconnection screen never shows.
FALLBACK_AFTER_S = 8.0
PROBE_EVERY_S = 2.0  # how often the relay is asked whether the input is published while a live runs
RETURN_PROBES = 2  # consecutive probes that must see the input again before the programme goes back to it
FALLBACK_RETRY_S = 2.0  # relaunch delay of a reconnection ffmpeg that died (no exponential backoff: it must stay up)


def backoff_delay(failures: int) -> float:
    """Delay before relaunch number `failures` (1 = first consecutive failure): 1, 2, 4, ... capped at 30 s."""
    return min(BACKOFF_MAX_S, BACKOFF_MIN_S * 2 ** max(0, failures - 1))


# Stand-in input of a rehearsal encoder (setup mode): a neutral picture and silence, in one lavfi source. The
# camera is not read there: nothing is published by the studio before a live, and nothing may reach the
# destinations (see `Encoder(rehearsal=True)`).
REHEARSAL_BG = "0x14201c"


def rehearsal_input(cfg) -> list[str]:
    """ffmpeg input options of the rehearsal source, sized and paced like the real programme."""
    graph = f"color=c={REHEARSAL_BG}:s={cfg.width}x{cfg.height}:r={cfg.fps}[out0];anullsrc=r=48000:cl=stereo[out1]"
    return ["-re", "-f", "lavfi", "-i", graph]


class Encoder:
    def __init__(self, cfg, run_dir: Path, log=print, rehearsal: bool = False):
        """`rehearsal`: a neutral picture for the setup view only (the Studio composes the programme it shows).

        No destination, no recording, no camera: the picture goes to the monitoring copy (`preview_url`) and
        nowhere else, so an operator setting up the screens never broadcasts anything."""
        self.cfg, self.log = cfg, log
        self.rehearsal = rehearsal
        self.run_dir = Path(run_dir)
        self.proc: subprocess.Popen | None = None
        self.preview: subprocess.Popen | None = None
        self.out_time = 0.0  # position (s) in the current recording, from -progress
        self.restarts = 0
        self._lock = threading.Lock()
        self.wanted = False
        # one recording per ffmpeg launch: (live_*.mkv, live_*_clean.mkv or None)
        self.recordings: list[tuple[str, str | None]] = []
        self._log_file = None
        self._spawned_at = 0.0  # monotonic time of the last ffmpeg launch
        self._dropped = False  # the tee muxer dropped an output of the current ffmpeg
        self._opened = False  # the current ffmpeg opened its source (it produced output)
        self._advanced_at = 0.0  # monotonic time its output last advanced
        self.failures = 0  # consecutive launches that never opened the source
        self._next_spawn = 0.0  # monotonic time before which no relaunch happens
        # Optional probe: False = the input is not published yet (ffmpeg would only fail and back off); None/True = go.
        self.source_ready = None
        self._waiting_since: float | None = None
        # Set while the programme is winding down (end screen): the encoder is never relaunched, nor judged stuck.
        self.hold = False
        # False for a session that is never clipped (a tarawih night): its recordings need no clean copy, which would
        # double the disk (and the work) of a night of hours. Read when a recording is opened.
        self.clean_wanted = True
        # Set by the orchestrator's disk probe (see diskwatch.py): too little space left to open a new recording.
        self.disk_critical = False
        self.recording_failed = False  # the recording output of the current ffmpeg failed on its own
        self._rec_slave: int | None = None
        # Set by the orchestrator while the live is being ended on purpose (end screen): never any reconnection screen
        # then, and one that is up is cut at once.
        self.no_fallback = False
        # Signal loss (see FALLBACK_AFTER_S): `fallback` is True while the current ffmpeg is the reconnection one.
        self.fallback = False
        self._had_signal = (
            False  # the current run opened its input at least once (a live that never had one is only waiting)
        )
        self._lost_since: float | None = None  # `clock()` when the relay stopped publishing the input
        self.lost_wall: float | None = None  # the same instant, wall clock (epoch s), for the status
        self._probe_at = 0.0
        self._back = 0  # consecutive probes that saw the input published again
        self._fallback_png: str | None = None
        self.clock = time.monotonic  # injectable (tests)
        self.wall = time.time

    # ------------------------------------------------------------------- command
    def new_recording(self) -> tuple[str, str | None]:
        c = self.cfg
        Path(c.record_dir).mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        rec = str(Path(c.record_dir) / f"live_{stamp}.mkv")
        clean = c.record_clean and self.clean_wanted
        return rec, (str(Path(c.record_dir) / f"live_{stamp}_clean.mkv") if clean else None)

    def ffmpeg_cmd(self, rec: str | None, clean: str | None) -> list[str]:
        c = self.cfg
        if self.rehearsal:
            rec = clean = None  # nothing is recorded in setup
        fit = (
            f"scale={c.width}:{c.height}:force_original_aspect_ratio=decrease,"
            f"pad={c.width}:{c.height}:(ow-iw)/2:(oh-ih)/2,fps={c.fps},setsar=1,format=yuv420p"
        )
        sound = "aresample=48000,aformat=channel_layouts=stereo"
        # Simple graphs, one per output stream: when the source changes size (WebRTC adapts to the network), ffmpeg
        # builds only the picture's again, and the sound goes on.
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostats", "-progress", "pipe:1",
            *(rehearsal_input(c) if self.rehearsal else [*source.input_options(c.camera_url), "-i", c.camera_url]),
            "-map", "0:v:0", "-map", "0:a:0", "-vf", fit, "-af", sound,
            "-c:v", "libx264", "-preset", x264_preset(), "-tune", "zerolatency",
            "-b:v", c.video_bitrate, "-maxrate", c.video_bitrate, "-bufsize", bufsize(c.video_bitrate),
            "-g", str(c.fps * 2), "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
            "-flags", "+global_header", "-f", "tee", self._tee_with_recording(rec),
        ]  # fmt: skip
        if clean:
            video = (
                ["-c:v", "copy"]
                if c.clean_copy
                else ["-vf", fit, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-g", str(c.fps * 2)]
            )
            cmd += [
                "-map", "0:v:0", "-map", "0:a:0", *video, "-af", sound,
                "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-f", "matroska", clean,
            ]  # fmt: skip
        return cmd

    def fallback_cmd(self, png: str) -> list[str]:
        """The reconnection ffmpeg: the still picture `png` (already the size of the programme) and silence, encoded
        like the programme (same fps, bit rate, GOP, audio) towards the same destinations and monitoring copy. No
        recording, no clean copy: nothing of it is kept."""
        c = self.cfg
        return [
            "ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostats",
            "-re", "-f", "image2", "-loop", "1", "-framerate", str(c.fps), "-i", png,
            "-re", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-vf", f"scale={c.width}:{c.height}:force_original_aspect_ratio=decrease,"
                   f"pad={c.width}:{c.height}:(ow-iw)/2:(oh-ih)/2,fps={c.fps},setsar=1,format=yuv420p",
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-preset", x264_preset(), "-tune", "zerolatency",
            "-b:v", c.video_bitrate, "-maxrate", c.video_bitrate, "-bufsize", bufsize(c.video_bitrate),
            "-g", str(c.fps * 2), "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
            "-flags", "+global_header", "-f", "tee", self._tee_targets(),
        ]  # fmt: skip

    def _tee_with_recording(self, rec: str | None) -> str:
        """The tee string of the programme: every destination, then the recording. The recording is `onfail=ignore` like
        the destinations: a full or failing disk must never cut the live (see `_read_errors`)."""
        outs = [t for t in self._tee_targets().split("|") if t]
        self._rec_slave = len(outs) if rec is not None else None  # the number ffmpeg gives that slave in its messages
        if rec is not None:
            outs.append(f"[f=matroska:onfail=ignore]{rec}")
        return "|".join(outs)

    def _tee_targets(self) -> str:
        """One tee output per destination: a platform that drops must not interrupt the others."""
        outs = [] if self.rehearsal else [f"[f=flv:onfail=ignore]{url}" for url in self.cfg.rtmp_urls]
        if self.cfg.preview_url:
            # the monitoring copy leaves through local UDP (never blocks) towards a separate ffmpeg
            outs.append(f"[f=mpegts:onfail=ignore]{PREVIEW_UDP}?pkt_size=1316")
        return "|".join(outs)

    def _spawn_preview(self):
        """Separate ffmpeg: UDP -> RTMP of the receiver. If it stalls, the programme is not affected."""
        if not self.cfg.preview_url or (self.preview and self.preview.poll() is None):
            return
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostats", "-fflags", "nobuffer",
            "-i", f"{PREVIEW_UDP}?fifo_size=2000000&overrun_nonfatal=1",
            "-c", "copy", "-f", "flv", self.cfg.preview_url,
        ]  # fmt: skip
        self.preview = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ------------------------------------------------------------------ life cycle
    def start(self):
        with self._lock:
            self.wanted = True
            self._spawn_preview()
            self._waiting_since = None
            self._next_spawn = 0.0
            self.fallback = self._had_signal = False
            self._lost_since = self.lost_wall = None
            self._probe_at, self._back = 0.0, 0
            if self._source_pending():
                self.log(_("ENCODER: waiting for the input to be published on the relay"))
            else:
                self._spawn()
        threading.Thread(target=self._watch, daemon=True, name="encoder-watch").start()

    def _source_pending(self) -> bool:
        """True while the relay does not publish the input yet (caller holds the lock). Gives up after
        SOURCE_WAIT_MAX_S, and on any doubt (no probe, probe error, unknown answer): ffmpeg is launched."""
        if self.rehearsal or self.source_ready is None:
            return False
        try:
            ready = self.source_ready()
        except Exception:  # noqa: BLE001
            ready = None
        if ready is not False:
            self._waiting_since = None
            return False
        now = time.monotonic()
        if self._waiting_since is None:
            self._waiting_since = now
        if now - self._waiting_since >= SOURCE_WAIT_MAX_S:
            self._waiting_since = None
            return False
        return True

    def _spawn(self):
        rec, clean = (None, None) if self.rehearsal else self.new_recording()
        self.recording_failed = False
        if self.disk_critical and not self.rehearsal:
            rec = clean = None  # no space: the live is broadcast, nothing is recorded (see diskwatch.py)
            self.log(_("ENCODER: disk space critical, starting ffmpeg without a recording"))
        if self.rehearsal:
            if self.failures == 0:
                self.log(
                    _("ENCODER: starting the setup programme (monitoring copy only, no destination, no recording)")
                )
        elif self.failures == 0:  # retries after a failure stay silent (the first failure was logged)
            self.log(
                _(
                    "ENCODER: starting ffmpeg -> {targets}  | recording {recording}{clean}",
                    targets=" , ".join(self.cfg.rtmp_urls),
                    recording=rec,
                    clean=f"  | clean {clean}" if clean else "",
                )
            )
        if self._log_file:
            self._log_file.close()
        self._log_file = open(self.run_dir / "encoder.log", "ab")
        self.out_time = 0.0
        self._opened = False
        self._dropped = False
        self._spawned_at = time.monotonic()
        if rec is not None or not self.rehearsal:
            # a launch without a recording still takes a number: the sessions on air in it point at no file, instead of
            # at the previous recording with this launch's positions
            self.recordings.append((rec, clean))
        self.proc = subprocess.Popen(
            self.ffmpeg_cmd(rec, clean), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1,
            encoding="utf-8", errors="replace",
        )  # fmt: skip
        threading.Thread(target=self._read_progress, args=(self.proc,), daemon=True).start()
        threading.Thread(target=self._read_errors, args=(self.proc, self._log_file), daemon=True).start()

    def _read_errors(self, proc, log_file):
        """Copies ffmpeg's stderr to encoder.log and notes a destination dropped for good.

        The tee muxer is `onfail=ignore`: when a destination breaks (typically after the source changed: the
        output starves long enough for the platform to cut the connection) ffmpeg keeps recording and never
        reconnects it. `_watch` relaunches such a process (new recording, every destination reconnected)."""
        assert proc.stderr is not None
        for line in proc.stderr:
            try:
                log_file.write(line.encode())
                log_file.flush()
            except (OSError, ValueError):
                pass  # log file closed by a relaunch: keep draining
            failed = SLAVE_FAILED.search(line) if proc is self.proc else None
            if failed and self._rec_slave is not None and int(failed.group(1)) == self._rec_slave:
                # the recording output failed (disk full, folder gone): the live goes on, the destinations stay up
                if not self.recording_failed:
                    self.recording_failed = True
                    self.log(_("ENCODER: the recording stopped (disk?), the live stream goes on without it"))
            elif failed:
                self._dropped = True

    def _read_progress(self, proc):
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.startswith("out_time_us="):
                try:
                    at = int(line.split("=")[1]) / 1e6
                    if at > self.out_time and proc is self.proc:
                        self._advanced_at = time.monotonic()
                    self.out_time = at
                    if proc is self.proc and not self._opened:
                        self._opened = self._had_signal = True  # ffmpeg is producing output: the source answered
                        if self.failures:
                            self.log(
                                _("ENCODER: source available again after {count} failed attempts", count=self.failures)
                            )
                            self.failures = 0
                except ValueError:
                    pass

    def _watch(self):
        while True:
            time.sleep(1.0)
            with self._lock:
                if not self.wanted:
                    return
                self._tick()

    def _tick(self):
        """One supervision pass (caller holds the lock)."""
        if self.preview and self.preview.poll() is not None:
            self.preview = None
            self._spawn_preview()
        self._watch_signal()
        if self.fallback:
            self._tick_fallback()
            return
        if self.proc and self.proc.poll() is not None:
            self._on_exit()
        elif self.proc and self._dropped and not self.hold:
            self._relaunch_dropped()
        elif not self.proc and self.wanted and not self.hold and time.monotonic() >= self._next_spawn:
            if not self._source_pending():
                self._spawn()
        if self._should_fall_back():
            self._enter_fallback()
        elif self._stuck():
            self.log(_("ENCODER: ffmpeg alive but stuck ({why}), forced restart", why="no output"))
            self.proc.kill()  # the next pass launches it again

    def _stuck(self) -> bool:
        """ffmpeg is alive but its output no longer advances (typically the source changed: OBS left, a Studio took the
        relay path, and the read of the input is wedged). One that is still opening its source is left alone."""
        return (
            self._opened
            and not self.hold
            and not self.fallback
            and self.alive()
            and time.monotonic() - max(self._spawned_at, self._advanced_at) >= STUCK_GRACE_S
        )

    # ------------------------------------------------------------------ signal loss
    def _watch_signal(self) -> None:
        """Asks the relay every PROBE_EVERY_S whether the input is still published (caller holds the lock).

        Only a clear answer counts: a source the relay cannot tell about (camera, OBS on another host, API down) is
        never taken for a lost one. A live that never had its input is just waiting for it: no loss either."""
        if self.rehearsal or self.source_ready is None or not self.wanted:
            return
        now = self.clock()
        if now < self._probe_at:
            return
        self._probe_at = now + PROBE_EVERY_S
        try:
            ready = self.source_ready()
        except Exception:  # noqa: BLE001
            ready = None
        if ready is None:
            return
        if ready:
            self._lost_since = self.lost_wall = None
            self._back += 1
        else:
            self._back = 0
            if self._lost_since is None and self._had_signal:
                self._lost_since, self.lost_wall = now, self.wall()

    def _should_fall_back(self) -> bool:
        return (
            self.wanted
            and not self.fallback
            and not self.hold
            and not self.no_fallback
            and self._lost_since is not None
            and self.clock() - self._lost_since >= FALLBACK_AFTER_S
        )

    def signal_lost_for(self) -> float | None:
        """Seconds since the signal was lost while the reconnection screen is on air, None otherwise."""
        if not self.fallback or self._lost_since is None:
            return None
        return max(0.0, self.clock() - self._lost_since)

    def _enter_fallback(self) -> None:
        """The input is gone: the programme ffmpeg is stopped and the reconnection one takes its place (caller holds the
        lock). Its recording is closed by the stop (SIGTERM), the next one only starts when the input is back."""
        p = self.proc
        self.fallback = True
        self._back = 0
        self.log(_("ENCODER: input lost, the reconnection screen is sent to the destinations"))
        if p and p.poll() is None:
            p.terminate()  # finalises the MKV cleanly
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
        self.proc = None
        self.restarts += 1
        self._spawn_fallback()

    def _spawn_fallback(self) -> None:
        if self._fallback_png is None:
            self._fallback_png = signal_screen.write(self.run_dir / "signal_lost.png", self.cfg.width, self.cfg.height)
        if self._log_file:
            self._log_file.close()
        self._log_file = open(self.run_dir / "encoder.log", "ab")
        self._dropped = False
        self._rec_slave = None
        self._spawned_at = time.monotonic()
        self.proc = subprocess.Popen(
            self.fallback_cmd(self._fallback_png), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
            bufsize=1, encoding="utf-8", errors="replace",
        )  # fmt: skip
        threading.Thread(target=self._read_errors, args=(self.proc, self._log_file), daemon=True).start()

    def _tick_fallback(self) -> None:
        """One supervision pass while the reconnection screen is on air (caller holds the lock)."""
        if self.hold or self.no_fallback:
            self._leave_fallback()  # the live is ending on purpose: cut at once, no reconnection screen
            return
        if self._back >= RETURN_PROBES:
            self._leave_fallback()
            self.log(_("ENCODER: input back, the programme resumes (new recording)"))
            self._spawn()
            return
        if self.proc and self.proc.poll() is not None:
            self.proc = None
            self._next_spawn = time.monotonic() + FALLBACK_RETRY_S
        elif self.proc and self._dropped and time.monotonic() - self._spawned_at >= STUCK_GRACE_S:
            self._dropped = False
            self.proc.kill()
        if not self.proc and time.monotonic() >= self._next_spawn:
            self._spawn_fallback()

    def _leave_fallback(self) -> None:
        """Stops the reconnection ffmpeg (caller holds the lock); the signal state starts over."""
        p, self.proc = self.proc, None
        self.fallback = False
        self._lost_since = self.lost_wall = None
        self._back = 0
        self.failures = 0
        self._next_spawn = 0.0
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()

    def _on_exit(self):
        """ffmpeg died (caller holds the lock). If it never opened its source, drop its empty recordings, back
        off exponentially and log only the first failure; otherwise relaunch quickly. Logged once per outage."""
        code = self.proc.returncode
        rec, clean = (None, None) if self.rehearsal else self.recordings[-1]
        self.proc = None
        self.restarts += 1
        if self._opened:
            self.log(
                _("ENCODER: ffmpeg stopped (code {code}), automatic restart #{count}", code=code, count=self.restarts)
            )
        else:
            self.failures += 1
            self._discard(rec, clean)
            if self.failures == 1:
                self.log(_("ENCODER: source unavailable (ffmpeg code {code}), retrying with backoff", code=code))
        self._next_spawn = time.monotonic() + (BACKOFF_MIN_S if self._opened else backoff_delay(self.failures))

    def _discard(self, *paths: str | None):
        """Remove the recordings of an attempt that never opened its source (empty or header-only files)."""
        for path in paths:
            if not path:
                continue
            try:
                os.unlink(path)
            except OSError:
                pass
        if self.recordings and self.recordings[-1][0] in paths:
            self.recordings.pop()

    def stop(self):
        with self._lock:
            self.wanted = False
            self.fallback = False
            self._lost_since = self.lost_wall = None
            p = self.proc
        if self.preview and self.preview.poll() is None:
            self.preview.terminate()
            try:
                self.preview.wait(timeout=3)  # the relay path is free again when the next publisher asks for it
            except subprocess.TimeoutExpired:
                self.preview.kill()
        self.preview = None
        if p and p.poll() is None:
            p.terminate()  # SIGTERM: ffmpeg finalises the MKV cleanly
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()
        if self._log_file:
            self._log_file.close()
            self._log_file = None
        self.log(_("ENCODER: stopped"))

    def _relaunch_dropped(self):
        """A destination was dropped by the tee muxer: kill ffmpeg so `_tick` relaunches it on every destination.
        A destination that breaks right at start-up (wrong key) is not retried in a loop: the grace applies."""
        if time.monotonic() - self._spawned_at >= STUCK_GRACE_S:
            self.log(_("ENCODER: ffmpeg alive but stuck ({why}), forced restart", why="destination dropped"))
            self._dropped = False
            self.proc.kill()

    def alive(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    def current_recording(self) -> str | None:
        """Recording currently being written (None = stream stopped, or reconnection screen: it is not recorded)."""
        return self.recordings[-1][0] if self.wanted and self.recordings and not self.fallback else None

    def position(self) -> tuple[int, float]:
        """(recording number, position in s within it). Stream stopped: the next recording, at 0 s."""
        if not self.wanted:
            return len(self.recordings), 0.0
        return len(self.recordings) - 1, self.out_time
