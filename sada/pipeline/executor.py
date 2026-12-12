"""Where the heavy processing runs: remote by default, a GPU executor only when one is configured.

The speech-to-text step is the heavy one. Three executors can run it, and only the first needs nothing:

* **remote** (the default, everywhere): the transcription provider of `pipeline.remote` (Groq, OpenAI or any
  compatible address). No GPU is assumed on the machine that runs Sada.
* **gpu** (optional): an OpenAI-compatible transcription endpoint running on a GPU machine, either a mosque's own
  PC or a GPU server shared by several mosques. It replaces the provider for the mosque (or instance) it is
  configured for; every other mosque keeps the remote default.
* **local** (explicit opt-in, `SADA_TRANSCRIPTION_MODE=local`): Whisper inside the process that runs the
  pipeline, for a machine that is itself the GPU PC (and for the offline clipping app).

Nothing here turns the GPU on by itself: with no `url`, `executor()` is `None` and everything goes remote.

Setting: `data/gpu.json` (or `SADA_GPU_CONFIG`), `{"url", "model", "key"}`. A mosque can have its own file,
`data/mosques/<slug>/gpu.json` (see the tenant config of the server); the instance file is the fallback.
Precedence, as everywhere: environment, then file.

    SADA_GPU_URL    root of the OpenAI-compatible API of the GPU executor  (default: none = no GPU)
    SADA_GPU_MODEL  model name sent to it                                   (default: large-v3)
    SADA_GPU_KEY    API key, when the executor asks for one                 (default: empty)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .filesettings import FileSettings

CONFIG_KEYS = ("url", "model", "key")
DEFAULT_MODEL = "large-v3"

_FILE = FileSettings("SADA_GPU_CONFIG", "gpu.json", CONFIG_KEYS, private=True)


@dataclass(frozen=True)
class GpuExecutor:
    url: str
    model: str
    key: str


def config_path():
    return _FILE.path()


def config(path: Path | None = None) -> dict:
    """Saved GPU executor setting (`path`: a mosque's own file). File missing or unreadable: {}."""
    return _FILE.read(path)


def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def executor(path: Path | None = None) -> GpuExecutor | None:
    """The configured GPU executor, or `None`: the default, which means everything runs remote."""
    cfg = config(path)
    url = (_text(os.environ.get("SADA_GPU_URL")) or _text(cfg.get("url"))).rstrip("/")
    if not url:
        return None
    model = _text(os.environ.get("SADA_GPU_MODEL")) or _text(cfg.get("model")) or DEFAULT_MODEL
    key = _text(os.environ.get("SADA_GPU_KEY")) or _text(cfg.get("key"))
    return GpuExecutor(url=url, model=model, key=key)


def save_config(*, url: str, model: str = "", key: str | None = None, path: Path | None = None) -> dict:
    """Writes the setting (the instance's, or the file of one mosque). An empty `url` switches the GPU option
    off (the key is kept for later).

    `key=None` (or empty) keeps the stored key: the back-office never receives it in clear.
    """
    data = {**config(path), "url": url.strip(), "model": model.strip()}
    fresh = (key or "").strip()
    if fresh:
        data["key"] = fresh
    elif "key" not in data:
        data["key"] = ""
    _FILE.write({k: data[k] for k in CONFIG_KEYS if k in data}, path)
    return view(path)


def view(path: Path | None = None) -> dict:
    """What the Settings screen shows: never the key, only whether one is set."""
    gpu = executor(path)
    return {
        "enabled": gpu is not None,
        "url": gpu.url if gpu else "",
        "model": gpu.model if gpu else "",
        "has_key": bool(gpu and gpu.key),
    }
