"""Live captions of the khutba: the mosque's choice, and what its orchestrator may send."""

from __future__ import annotations

import json
import re

from sqlalchemy import update

from ..i18n import _
from ..pipeline import remote as remote_transcription
from . import captions_live, captions_remote, captions_studio, orm, screen_devices
from .context import Invalid
from .models import Mosque

ENGINES = ("local", "gladia")
KINDS = ("speech", "verse")
MAX_TEXT = 700
MAX_BODY = 32 * 1024
MAX_BATCH = 8
_REF = re.compile(r"^\d{1,3}:\d{1,3}$")
_RUN = re.compile(r"^[a-f0-9]{8,32}$")


def remote_ready() -> bool:
    """A key for the live provider is saved on this instance."""
    return bool(remote_transcription.live_key())


def _engine(mosque: dict) -> str:
    engine = mosque.get("captions_engine")
    return engine if engine in ENGINES else "local"


def automatic(mosque: dict) -> bool:
    """Sentences may be translated by the machine. Otherwise only sure texts are shown: verses in their published
    translation, fixed formulas, what was said in French. Off by default: about a third of what the machine translates
    of a real khutba is wrong."""
    return bool(mosque.get("captions_automatic", 0))


def view(mosque: dict) -> dict:
    """What the console shows. Never the key, only whether there is one."""
    enabled = bool(mosque.get("captions_screens", 0))
    return {
        "enabled": enabled,
        "engine": _engine(mosque),
        "automatic": automatic(mosque),
        "remote_translation": bool(mosque.get("captions_remote_translation", 0)),
        "remote_available": remote_ready(),
        "state": captions_live.status(mosque["id"]) if enabled else "off",
    }


def wanted(mosque: dict) -> dict:
    """What the orchestrator needs to know. Without a key the remote provider is not even tried."""
    return {
        "enabled": bool(mosque.get("captions_screens", 0)),
        "engine": _engine(mosque) if remote_ready() else "local",
        "machine": automatic(mosque),
        "translate": automatic(mosque) and bool(mosque.get("captions_remote_translation", 0)),
    }


def on_studio(mosque: dict) -> bool:
    """The captions are wanted, with models that may run in Sada Studio."""
    choice = wanted(mosque)
    return choice["enabled"] and choice["engine"] == "local"


def save(conn, mosque: dict, form: dict) -> dict:
    """Validates and saves; returns the columns that changed."""
    enabled = form.get("enabled")
    engine = form.get("engine", _engine(mosque))
    translation = form.get("remote_translation", bool(mosque.get("captions_remote_translation", 0)))
    machine = form.get("automatic", automatic(mosque))
    if not all(isinstance(value, bool) for value in (enabled, translation, machine)):
        raise Invalid(_("Choose whether the khutba is captioned on screens."))
    if engine not in ENGINES:
        raise Invalid(_("Unknown captions engine."))
    if engine == "gladia" and _engine(mosque) != "gladia" and not remote_ready():
        raise Invalid(_("No Gladia key is saved on this instance: ask its administrator."))
    values = {
        "captions_screens": int(enabled),
        "captions_engine": engine,
        "captions_automatic": int(machine),
        "captions_remote_translation": int(translation),
    }
    changed = {k: v for k, v in values.items() if mosque.get(k) != v}
    if changed:
        conn.execute(update(Mosque).where(Mosque.id == mosque["id"]).values(**changed))
        orm.done(conn)
        screen_devices.invalidate_captions_setting(mosque["id"])
        if not enabled:
            captions_live.clear(mosque["id"])
        if not enabled or engine != "local":
            captions_studio.clear(mosque["id"])
        if not enabled or engine != "gladia":
            captions_remote.close_all(conn, mosque["id"])
    return changed


def batch(raw: bytes) -> tuple[str, int, str, list[dict]] | None:
    """(run, n, state, segments) of what an orchestrator sent, or None when anything in it is not as expected."""
    if len(raw) > MAX_BODY:
        return None
    try:
        body = json.loads(raw)
        run, n, state, given = body["run"], body["n"], body["state"], body.get("segments") or []
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if not (isinstance(run, str) and _RUN.match(run) and type(n) is int and n >= 0 and state in captions_live.STATES):
        return None
    if not isinstance(given, list) or len(given) > MAX_BATCH:
        return None
    segments = []
    for item in given:
        if not isinstance(item, dict):
            return None
        text, kind, ref = item.get("text"), item.get("kind"), item.get("ref")
        if not isinstance(text, str) or not 0 < len(text.strip()) <= MAX_TEXT or kind not in KINDS:
            return None
        # a verse always says which one it is; ordinary speech never carries a reference
        if (kind == "verse") != (isinstance(ref, str) and bool(_REF.match(ref))) or (kind == "speech" and ref):
            return None
        segments.append({"text": " ".join(text.split()), "kind": kind, "ref": ref if kind == "verse" else None})
    return run, n, state, segments
