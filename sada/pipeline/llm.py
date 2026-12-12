"""Language-model call: OpenAI or Anthropic endpoint, local by default.

Nothing to install on the side: SADA_LLM_URL points to a compatible server (Ollama, llama.cpp, LM Studio,
vLLM, or an Anthropic API). Without the variable, we target a local Ollama; if nothing answers, the call returns None
and the pipeline goes on with its fallbacks (extractive summary, fixed translations).

    SADA_LLM_URL        http://127.0.0.1:11434/v1        (API root)
    SADA_LLM_MODEL      qwen2.5:7b-instruct
    SADA_LLM_API_KEY    (empty locally)
    SADA_LLM_PROTOCOL   openai | anthropic | claude-cli  (deduced from the URL by default)
    SADA_LLM_TIMEOUT    timeout in seconds (default: 420 for the summary, 600 for the translation)

`claude-cli` stays available for the old behaviour (`claude -p` binary run as a subprocess):
it is no longer the default, it must be requested explicitly.
"""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from .. import httpclient, telemetry
from ..config import pick
from ..i18n import _
from .filesettings import FileSettings

DEFAULT_URL = "http://127.0.0.1:11434/v1"
DEFAULT_MODEL = "qwen2.5:7b-instruct"
ANTHROPIC_VERSION = "2023-06-01"
CONFIG_KEYS = ("enabled", "url", "model", "protocol", "key")

# process-local setting (back-office, tests): takes precedence over the environment
_OVERRIDE: dict = {}


_FILE = FileSettings("SADA_LLM_CONFIG", "llm.json", CONFIG_KEYS, private=True)


def config_path() -> Path:
    return _FILE.path()


def config() -> dict:
    """Settings saved from the back-office (Settings → Mosque). File missing or unreadable: {}."""
    return _FILE.read()


def save_config(enabled: bool, url: str = "", model: str = "", protocol: str = "") -> None:
    """Write the model setting (local file, readable by the pipeline started alongside).

    The API key is never written here: absent from the web form, it is only kept if it was
    set by hand in the file (permissions 600).
    """
    data = {"enabled": bool(enabled), "url": url.strip(), "model": model.strip(), "protocol": protocol.strip()}
    if old_key := config().get("key"):
        data["key"] = old_key
    _FILE.write(data)


def use(**kw) -> None:
    """Settings forced on the current process (take precedence over the environment and the file)."""
    _OVERRIDE.clear()
    _OVERRIDE.update({k: v for k, v in kw.items() if k in CONFIG_KEYS and v is not None})


def enabled() -> bool:
    """Switch: process setting, then SADA_LLM_ENABLED, then the file, otherwise enabled."""
    if "enabled" in _OVERRIDE:
        return bool(_OVERRIDE["enabled"])
    env = os.environ.get("SADA_LLM_ENABLED", "").strip().lower()
    if env:
        return env not in ("0", "off", "false", "no", "non")
    return bool(config().get("enabled", True))


def label() -> str:
    """Short name of the effective method (pipeline startup log)."""
    return settings().label()


@dataclass(frozen=True)
class Settings:
    url: str
    model: str
    key: str
    protocol: str

    def label(self) -> str:
        """Short name of the method, written into the notes and the translation cache."""
        return protocol_for(self.protocol).label(self)


def settings(
    url: str | None = None, model: str | None = None, key: str | None = None, protocol: str | None = None
) -> Settings:
    """Effective settings: argument, process setting, environment, back-office file, default."""
    cfg = config()
    # same precedence as the orchestrator configuration (config.pick): argument > process > env > file > default
    value = FileSettings.value
    url = value(cli=url, override=_OVERRIDE.get("url"), env="SADA_LLM_URL", cfg=cfg.get("url"), default=DEFAULT_URL)
    url = url.rstrip("/")
    model = value(
        cli=model, override=_OVERRIDE.get("model"), env="SADA_LLM_MODEL", cfg=cfg.get("model"), default=DEFAULT_MODEL
    )
    # The saved protocol only holds for the saved address: if the address changes (back-office
    # setting, environment variable, argument), the protocol is deduced again from the address.
    cfg_proto = (cfg.get("protocol") or "").strip().lower() if (cfg.get("url") or "").rstrip("/") == url else ""
    proto = value(
        cli=protocol, override=_OVERRIDE.get("protocol"), env="SADA_LLM_PROTOCOL", cfg=cfg_proto, default=""
    ).strip().lower() or _guess_protocol(url)
    if key is None:  # an empty key given explicitly stays empty
        key = pick(os.environ.get("SADA_LLM_API_KEY"), cfg.get("key"), "")
    return Settings(url=url, model=model, key=key, protocol=proto)


def _guess_protocol(url: str) -> str:
    """Deduce the API format from the address: « /messages » or an anthropic host speaks the Anthropic format."""
    low = (url or "").lower().rstrip("/")
    return "anthropic" if "anthropic" in low or low.endswith("/messages") else "openai"


def ask_json(prompt: str, timeout: int, log=print, *, url=None, model=None, key=None, protocol=None) -> dict | None:
    """JSON response from the model, or None if it is unavailable (the pipeline always has a fallback)."""
    if not enabled():
        log(_("LLM disabled (SADA_LLM_ENABLED=0): falling back without a model"))
        return None
    s = settings(url, model, key, protocol)
    try:
        text = protocol_for(s.protocol).ask(s, prompt, timeout, log)
    except Exception as e:  # noqa: BLE001 — a missing or slow model must not break the pipeline
        log(_("LLM unavailable ({model}): {error}", model=s.label(), error=e))
        return None
    if not text:
        return None
    d = _json_object(text)
    if d is None:
        log(_("LLM: response without a JSON object ({excerpt})", excerpt=f"{text[:200]!r}"))
    return d


def _json_object(text: str) -> dict | None:
    """JSON object of the response: the whole response if possible, otherwise the first {...} block."""
    try:
        d = json.loads(text)
        return d if isinstance(d, dict) else None
    except ValueError:
        pass
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


#: 429 (débit dépassé, palier gratuit de Groq notamment) : on attend puis on relance, au plus tant de fois.
RATE_LIMIT_RETRIES = 8
RATE_LIMIT_MAX_WAIT = 90.0


def _retry_after(response: httpx.Response, attempt: int) -> float:
    """Délai demandé par le serveur (`retry-after`), sinon un recul exponentiel borné."""
    try:
        wait = float(response.headers.get("retry-after") or 0)
    except (TypeError, ValueError):
        wait = 0.0
    return min(RATE_LIMIT_MAX_WAIT, max(wait, 2.0 * 2**attempt))


def _post(url: str, body: dict, headers: dict, timeout: int) -> dict:
    for attempt in range(RATE_LIMIT_RETRIES + 1):
        response = httpx.post(url, json=body, headers={"User-Agent": httpclient.USER_AGENT, **headers}, timeout=timeout)
        if response.status_code == 429 and attempt < RATE_LIMIT_RETRIES:
            time.sleep(_retry_after(response, attempt))
            continue
        response.raise_for_status()
        return response.json()
    raise AssertionError("unreachable")


def _observed(ask):
    """`Protocol.ask` wrapped in a telemetry operation labelled by the protocol."""

    @functools.wraps(ask)
    def wrapper(self, *args, **kwargs):
        with telemetry.get().track("llm", protocol=self.key):
            return ask(self, *args, **kwargs)

    return wrapper


class Protocol:
    """One way of talking to a model: how it is named and how a prompt is sent.

    The `ask` of every subclass is observed (calls, errors, latency, span) under the protocol's `key`,
    with no prompt, answer, model name or address in the telemetry.
    """

    key = "custom"  # label of the protocol in the metrics

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        if "ask" in cls.__dict__:
            cls.ask = _observed(cls.__dict__["ask"])

    def label(self, s: Settings) -> str:
        """Short name of the method, written into the notes and the translation cache."""
        return f"{s.protocol} · {s.model}"

    def ask(self, s: Settings, prompt: str, timeout: int, log) -> str:
        raise NotImplementedError


class OpenAIProtocol(Protocol):
    """OpenAI-compatible `chat/completions` (Ollama, llama.cpp, LM Studio, vLLM, Groq...). Default."""

    key = "openai"

    def ask(self, s: Settings, prompt: str, timeout: int, log) -> str:
        url = s.url if s.url.endswith("/chat/completions") else f"{s.url}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if s.key:
            headers["Authorization"] = f"Bearer {s.key}"
        body = {"model": s.model, "temperature": 0, "stream": False, "messages": [{"role": "user", "content": prompt}]}
        d = _post(url, body, headers, timeout)
        choices = d.get("choices") or []
        if not choices:
            raise RuntimeError(_("response without “choices”: {body}", body=json.dumps(d)[:200]))
        return (choices[0].get("message") or {}).get("content") or ""


class AnthropicProtocol(Protocol):
    """Anthropic `messages` API."""

    key = "anthropic"

    def ask(self, s: Settings, prompt: str, timeout: int, log) -> str:
        url = s.url if s.url.endswith("/messages") else f"{s.url}/messages"
        headers = {"Content-Type": "application/json", "anthropic-version": ANTHROPIC_VERSION}
        if s.key:
            headers["x-api-key"] = s.key
        body = {
            "model": s.model,
            "max_tokens": 8192,
            "temperature": 0,
            "messages": [{"role": "user", "content": prompt}],
        }
        d = _post(url, body, headers, timeout)
        return "".join(b.get("text", "") for b in d.get("content") or [] if b.get("type") == "text")


class ClaudeCliProtocol(Protocol):
    """Old behaviour: `claude` binary as a subprocess (disabled by default)."""

    key = "claude-cli"

    def label(self, s: Settings) -> str:
        return "claude -p"

    def ask(self, s: Settings, prompt: str, timeout: int, log) -> str:
        exe = shutil.which("claude")
        if not exe:
            raise RuntimeError(_("“claude” binary not found."))
        r = subprocess.run(
            [exe, "-p", "--output-format", "text"], input=prompt, capture_output=True, text=True, timeout=timeout
        )
        if r.returncode != 0:
            raise RuntimeError(_("claude -p failed ({code}) {error}", code=r.returncode, error=r.stderr[:300]))
        return r.stdout


#: Protocols by name (`SADA_LLM_PROTOCOL`). An unknown name behaves like the OpenAI format, as before.
PROTOCOLS: dict[str, Protocol] = {
    "openai": OpenAIProtocol(),
    "anthropic": AnthropicProtocol(),
    "claude-cli": ClaudeCliProtocol(),
}


def protocol_for(name: str) -> Protocol:
    return PROTOCOLS.get(name) or PROTOCOLS["openai"]


def _ask_http(s: Settings, prompt: str, timeout: int, log) -> str:
    """One HTTP round trip, in the format of the chosen protocol (claude-cli has none: OpenAI format)."""
    proto = protocol_for(s.protocol)
    if isinstance(proto, ClaudeCliProtocol):
        proto = PROTOCOLS["openai"]
    return proto.ask(s, prompt, timeout, log)


def probe(timeout: int = 8) -> tuple[bool, str]:
    """Does the model answer? Independent of the switch: this is the « Test » button of the back-office."""
    s = settings()
    try:
        _ask_http(s, 'Réponds uniquement {"ok": true}.', timeout, lambda m: None)
    except Exception as e:  # noqa: BLE001 — the message is shown as is to the administrator
        return False, _("{model} unreachable: {error}", model=s.label(), error=e)
    return True, _("{model} answers.", model=s.label())
