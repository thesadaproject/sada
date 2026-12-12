"""Where ffmpeg and ffprobe are: one lookup for the whole engine, however it is run.

The desktop clipping app ships its own copies and says where in `SADA_CLIPS_FFMPEG` / `SADA_CLIPS_FFPROBE`
(`SADA_FFMPEG` / `SADA_FFPROBE` do the same on a server). Otherwise: the PATH, the copy shipped next to the
app (`tools/bin`) by the all-in-one install, then the user's `~/.local/bin` (a user service does not inherit
the login PATH).
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from ..i18n import _

_SEARCH = (Path(__file__).resolve().parents[2] / "tools" / "bin", Path.home() / ".local" / "bin")


def _find(name: str, *env: str) -> str | None:
    for var in env:
        exe = os.getenv(var)
        if exe and Path(exe).is_file():
            return exe
    exe = shutil.which(name)
    if exe:
        return exe
    for folder in _SEARCH:
        for candidate in (f"{name}.exe", name):
            if (folder / candidate).exists():
                return str(folder / candidate)
    return None


def find_ffmpeg() -> str | None:
    return _find("ffmpeg", "SADA_CLIPS_FFMPEG", "SADA_FFMPEG")


def find_ffprobe() -> str | None:
    return _find("ffprobe", "SADA_CLIPS_FFPROBE", "SADA_FFPROBE")


def ffmpeg() -> str:
    """The ffmpeg to run; raises when there is none, so a render never starts a command that cannot work."""
    exe = find_ffmpeg()
    if not exe:
        raise RuntimeError(_("ffmpeg not found on this machine."))
    return exe


def ffprobe() -> str:
    exe = find_ffprobe()
    if not exe:
        raise RuntimeError(_("ffprobe not found on this machine."))
    return exe
