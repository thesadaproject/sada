"""Orchestrator configuration: JSON file, environment, command line.

ONE precedence rule for every setting, applied by `Config.load`:
command line > SADA_<FIELD> environment > --config file > default. A setting counts as given
when it is neither None nor an empty string, so an unset flag never erases the file.

The state-machine settings (schedule, signals) are those of MachineParams."""

from __future__ import annotations

import json
import os
from dataclasses import MISSING, dataclass, field, fields, replace
from pathlib import Path

from . import paths
from .events import KHUTBA_TITLE
from .state import MachineParams, SessionParams

ENV_PREFIX = "SADA_"


def pick(*candidates):
    """First value that is set (neither None nor ""), last candidate as default: the one rule."""
    for c in candidates[:-1]:
        if c is not None and c != "":
            return c
    return candidates[-1] if candidates else None


def env_name(name: str) -> str:
    """Environment variable of a setting: SADA_<FIELD>."""
    return ENV_PREFIX + name.upper()


def convert(raw, template):
    """Value read as text (environment, command line) turned into the type of the default."""
    if isinstance(template, bool):
        return str(raw).strip().lower() in ("1", "true", "yes", "on", "oui")
    if isinstance(template, int):
        return int(raw)
    if isinstance(template, float):
        return float(raw)
    if isinstance(template, (list, tuple)):
        return [x.strip() for x in str(raw).split(",") if x.strip()]
    return str(raw)


@dataclass
class Config(MachineParams):
    # --- Inputs / outputs ---------------------------------------------------
    camera_url: str = "rtsp://127.0.0.1:8554/cam"
    # RTMP outputs: the same stream is sent to every destination (tee muxer), in one ffmpeg.
    # In production: rtmps://live-api-s.facebook.com:443/rtmp/<key> and
    # rtmps://a.rtmp.youtube.com/live2/<key>; the keys come from SADA_RTMP_URLS (comma-separated).
    # In demo mode: a single local server playing Facebook's role.
    rtmp_urls: list[str] = field(default_factory=list)
    # Monitoring copy of the programme, always sent (whatever the destinations) so the back office
    # can show the live without any platform credentials. SADA_PREVIEW_URL, empty = none.
    preview_url: str = field(default_factory=lambda: os.environ.get("SADA_PREVIEW_URL", ""))
    record_dir: str = str(paths.RECORDINGS)
    state_dir: str = str(paths.STATE)
    width: int = 1280
    height: int = 720
    fps: int = 30
    video_bitrate: str = "2500k"
    # Clean recording (camera without overlay) for clips: live_*_clean.mkv, in the same ffmpeg.
    record_clean: bool = True
    clean_copy: bool = True  # camera stream copy (original quality); False = x264 crf 18, 1280x720
    # --- Schedule -----------------------------------------------------------
    # Leave empty for the mosque: configure the Mawaqit URL (cli --mawaqit-url / Settings → Mosque)
    # or impose the times (cli --times, jumua_times_override field).
    mawaqit_url: str = ""
    mawaqit_cache: str = str(paths.CACHE / "mawaqit.json")
    jumua_times_override: list[str] = field(default_factory=list)  # e.g. ["12:30", "13:30"]
    events_file: str = str(paths.EVENTS)  # programme: dars, conferences
    # --- Simulated clock ----------------------------------------------------
    sim_start: str | None = None  # "HH:MM": simulated start time (None = real time)
    sim_speed: float = 1.0  # acceleration outside the khutba
    # --- Signals ------------------------------------------------------------
    vad_aggressiveness: int = 3
    vad_ratio: float = 0.5  # share of voiced frames over 1 s to call it "voice"
    # Slug of the mosque this orchestrator serves: only used to label its telemetry (SADA_MOSQUE_SLUG).
    mosque_slug: str = ""
    # --- Overlay (mosque identity, to be defined for each mosque) ------------
    mosque_name: str = ""  # e.g. "Mosquée Assalam" (footer, khutba banner, API)
    mosque_name_ar: str = ""  # e.g. "مسجد السلام" (empty: only the Latin name is shown)
    logo: str = ""  # path of the mosque logo (jpg/png); empty = neutral emblem drawn
    # --- Presence at the minbar (v1: motion, without YOLO) ------------------
    presence: str = "off"  # off | motion
    presence_threshold: float = 0.004  # share of pixels in the zone that change to call it "motion"
    presence_roi: list[float] = field(default_factory=lambda: [0.0, 0.0, 1.0, 1.0])  # x0,y0,x1,y1 as fractions
    presence_hold_s: float = 8.0  # a motion counts as "present" for this delay
    presence_pixel_delta: int = 12  # level difference (0-255) counted as a real change
    presence_fps: float = 2.0  # analysed frames per second (2 is enough, negligible cost)
    presence_width: int = 160
    presence_height: int = 90
    # --- Face at the minbar (YuNet, CPU): start and end of the khutba ---------
    # (how long a face must stay to start a session: `face_start_s`, a state-machine setting)
    face: str = "yunet"  # off | yunet
    face_threshold: float = 0.6  # minimum score for a frontal face
    face_hold_s: float = 4.0  # a face seen counts as "present" for this delay
    face_min_size: float = (
        0.06  # smallest face that starts a session, as a share of the zone's width (a crowd is small)
    )
    face_roi: list[float] = field(default_factory=lambda: [0.0, 0.0, 1.0, 1.0])  # x0,y0,x1,y1 as fractions
    face_fps: float = 3.0  # analysed frames per second
    face_width: int = 640
    face_height: int = 360
    title: str = KHUTBA_TITLE
    # Free texts of the live screens (Settings → Écrans): {"avant": {"foot": "…"}}; empty = default
    screen_texts: dict = field(default_factory=dict)
    dark_green: str = "#1E7A3C"
    # --- Notifications (webhook or Telegram; nothing published) --------------
    notify_url: str = ""  # generic webhook (Discord, Slack, n8n…) that receives {"text": ...}
    telegram_token: str = ""  # Telegram bot: token and conversation, to be kept out of the repository
    telegram_chat: str = ""
    # --- API ----------------------------------------------------------------
    api_host: str = "127.0.0.1"
    api_port: int = 8088
    api_token: str = ""  # if set: X-Token header required
    # Base of the 5 local ports that drive the encoder (audio, then video): distinct per
    # orchestrator when several share one machine without containers.
    zmq_port: int = 5556
    # Same, for the setup rehearsal encoder (SADA_ZMQ_PORT_SETUP). 0 = the block right after the live's; set it
    # when another orchestrator of the machine already sits there.
    zmq_port_setup: int = 0
    # --- Back-office (same machine) ------------------------------------------
    # Where to ask for the settings an administrator saved in the interface (notifications).
    backoffice_url: str = "http://127.0.0.1:8090"
    # At start, how long to wait for it (deployed together, it often boots second) before falling
    # back on the caches: the plan, the screens and the replays are all read from it.
    backoffice_wait_s: float = 90.0

    @classmethod
    def load(cls, path: str | None = None, **overrides) -> Config:
        """Effective configuration, one setting at a time: flag > environment > file > default."""
        data = json.loads(Path(path).read_text()) if path else {}
        vals = {}
        for f in fields(cls):
            template = (
                f.default
                if f.default is not MISSING
                else (f.default_factory() if f.default_factory is not MISSING else None)
            )
            raw = pick(overrides.get(f.name), os.environ.get(env_name(f.name)), data.get(f.name), None)
            if raw is None:
                continue
            if isinstance(template, SessionParams):  # nested section: {"khutba": {...}}
                vals[f.name] = raw if isinstance(raw, SessionParams) else replace(template, **raw)
            elif isinstance(raw, str):
                vals[f.name] = convert(raw, template)
            else:
                vals[f.name] = raw
        return cls(**vals)
