"""Build the frozen Python backend into desktop/build/backend using PyInstaller."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

APP_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = APP_ROOT.parent.parent
DIST_DIR = APP_ROOT / "desktop" / "build" / "backend"
WORK_DIR = APP_ROOT / "build" / "pyinstaller"


def main() -> None:
    sep = ";" if os.name == "nt" else ":"
    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    DIST_DIR.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        "sada-clips-backend",
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(WORK_DIR),
        "--specpath",
        str(WORK_DIR),
        "--add-data",
        f"{REPO_ROOT / 'assets' / 'fonts'}{sep}assets/fonts",
        "--add-data",
        f"{REPO_ROOT / 'sada' / 'locales'}{sep}sada/locales",
        "--hidden-import",
        "uvicorn.logging",
        "--hidden-import",
        "uvicorn.loops",
        "--hidden-import",
        "uvicorn.loops.auto",
        "--hidden-import",
        "uvicorn.protocols",
        "--hidden-import",
        "uvicorn.protocols.http",
        "--hidden-import",
        "uvicorn.protocols.http.auto",
        "--hidden-import",
        "uvicorn.protocols.websockets",
        "--hidden-import",
        "uvicorn.protocols.websockets.auto",
        "--hidden-import",
        "uvicorn.lifespan",
        "--hidden-import",
        "uvicorn.lifespan.on",
        "--hidden-import",
        "sqlalchemy.dialects.sqlite",
        str(REPO_ROOT / "sada" / "clips_app" / "desktop_server.py"),
    ]
    print("Running:", " ".join(cmd))
    subprocess.run(cmd, check=True, cwd=str(REPO_ROOT))


if __name__ == "__main__":
    main()
