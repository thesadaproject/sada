"""Settings of the offline clipping app: where its data lives, and its own database.

Everything that cuts, subtitles and brands a video is the engine in `sada.pipeline`, the same code the server
runs; this app only keeps its own small catalogue (mosques, videos, clips) in a local SQLite file. Where ffmpeg is
comes from the engine too (`sada.pipeline.binaries`: `SADA_CLIPS_FFMPEG`, then the PATH).
"""

import os
from dataclasses import dataclass
from pathlib import Path

from .. import paths


def _default_database_url(data_dir: Path) -> str:
    explicit = os.getenv("SADA_CLIPS_DATABASE_URL")
    if explicit:
        return explicit
    return f"sqlite:///{(data_dir / 'sada_clips.db').resolve().as_posix()}"


DATA = Path(os.getenv("SADA_CLIPS_DATA_DIR", str(paths.ROOT / "data")))


@dataclass(frozen=True)
class Settings:
    data_dir: Path = DATA
    database_url: str = _default_database_url(DATA)


settings = Settings()
