"""Default paths for standalone Sada Clips & Habillage (dev and frozen desktop builds)."""

import os
import sys
from pathlib import Path


def _resolve_root() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and meipass:
        return Path(meipass)
    return Path(__file__).resolve().parents[2]


ROOT = _resolve_root()
ASSETS = Path(os.getenv("SADA_CLIPS_ASSETS_DIR", str(ROOT / "assets")))
FONTS = Path(os.getenv("SADA_CLIPS_FONTS_DIR", str(ASSETS / "fonts")))
DATA = Path(os.getenv("SADA_CLIPS_DATA_DIR", str(ROOT / "data")))
UPLOADS = DATA / "uploads"
OUTPUT = DATA / "output"
CACHE = DATA / "cache"
DB_PATH = DATA / "sada_clips.db"
