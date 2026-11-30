"""Desktop backend entry point for the Electron bundle (PyInstaller target)."""

from __future__ import annotations

import argparse
import multiprocessing
import os
from pathlib import Path

import uvicorn

from sada.clips_app.app import app
from sada.clips_app.config import settings


def main() -> None:
    multiprocessing.freeze_support()
    parser = argparse.ArgumentParser(description="Sada Clips desktop backend")
    parser.add_argument("--host", default=os.getenv("SADA_CLIPS_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("SADA_CLIPS_PORT", "8765")))
    args = parser.parse_args()

    Path(settings.data_dir).mkdir(parents=True, exist_ok=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
