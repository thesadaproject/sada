"""Default repository locations (mode A: everything runs on the mosque's computer)."""

import sys
from pathlib import Path

_meipass = getattr(sys, "_MEIPASS", None)
ROOT = Path(_meipass) if (getattr(sys, "frozen", False) and _meipass) else Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
FONTS = ASSETS / "fonts"
DATA = ROOT / "data"
STATE = DATA / "state"  # one folder per orchestrator run (sessions.json, logs)
RECORDINGS = DATA / "recordings"
OUTPUT = DATA / "output"  # pipeline outputs: <run>/session<n>/
CACHE = DATA / "cache"
EVENTS = DATA / "events.json"  # programme of dars and conferences, read by both processes
PUBLISHED = DATA / "published"
BACKOFFICE_DB = DATA / "backoffice" / "sada.db"
INTERNAL_TOKEN = DATA / "internal.token"  # local secret shared by the two processes
