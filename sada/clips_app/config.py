from dataclasses import dataclass
from pathlib import Path
import os
import shutil

from .paths import DATA, FONTS


def _default_database_url(data_dir: Path) -> str:
    explicit = os.getenv("SADA_CLIPS_DATABASE_URL")
    if explicit:
        return explicit
    return f"sqlite:///{(data_dir / 'sada_clips.db').resolve().as_posix()}"


@dataclass(frozen=True)
class Settings:
    data_dir: Path = DATA
    database_url: str = _default_database_url(DATA)
    ffmpeg_bin: str = os.getenv("SADA_CLIPS_FFMPEG", "ffmpeg")
    ffprobe_bin: str = os.getenv("SADA_CLIPS_FFPROBE", "ffprobe")
    fonts_dir: Path = FONTS


settings = Settings()


def pick(*candidates):
    """First value that is set (neither None nor empty string), last candidate as default."""
    for c in candidates[:-1]:
        if c is not None and c != "":
            return c
    return candidates[-1] if candidates else None


def find_ffmpeg() -> str | None:
    exe = shutil.which(settings.ffmpeg_bin) or shutil.which("ffmpeg")
    if exe:
        return exe
    if Path(settings.ffmpeg_bin).is_file():
        return str(Path(settings.ffmpeg_bin))
    for bin_ in (Path(__file__).resolve().parents[1] / "tools" / "bin", Path.home() / ".local" / "bin"):
        for name in ("ffmpeg.exe", "ffmpeg"):
            if (bin_ / name).exists():
                return str(bin_ / name)
    return None


def find_ffprobe() -> str | None:
    exe = shutil.which(settings.ffprobe_bin) or shutil.which("ffprobe")
    if exe:
        return exe
    if Path(settings.ffprobe_bin).is_file():
        return str(Path(settings.ffprobe_bin))
    for bin_ in (Path(__file__).resolve().parents[1] / "tools" / "bin", Path.home() / ".local" / "bin"):
        for name in ("ffprobe.exe", "ffprobe"):
            if (bin_ / name).exists():
                return str(bin_ / name)
    return None
