"""Uthmani Qur'an words and French verse translations for Sada Studio."""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

from ..pipeline.quran import load_verses

_ROOT = Path(__file__).resolve().parents[2]
_SOURCE_ASSETS = _ROOT / "web" / "public" / "quran"
_BUILT_ASSETS = _ROOT / "web" / "dist" / "quran"
_CACHE: dict[int, tuple[bytes, str]] = {}
_TRANSLATIONS: dict[tuple[int, int], str] | None = None
_LOCK = threading.Lock()


def _translations() -> dict[tuple[int, int], str]:
    """Load Hamidullah once; a missing/unavailable edition leaves all French values null."""
    global _TRANSLATIONS
    if _TRANSLATIONS is None:
        try:
            verses = load_verses()
            _TRANSLATIONS = {
                (int(verse["surah"]), int(verse["ayah"])): verse.get("fr")
                for verse in verses
                if isinstance(verse, dict) and verse.get("surah") and verse.get("ayah")
            }
        except Exception:  # noqa: BLE001 — recitation must still work without the optional translation
            _TRANSLATIONS = {}
    return _TRANSLATIONS


def get(surah: int) -> tuple[bytes, str] | None:
    """Return the cached JSON bytes and strong ETag for a surah, or None if it is unknown."""
    if not 1 <= surah <= 114:
        return None
    with _LOCK:
        cached = _CACHE.get(surah)
        if cached is not None:
            return cached
        path = _SOURCE_ASSETS / f"{surah}.json"
        if not path.is_file():
            path = _BUILT_ASSETS / f"{surah}.json"
        try:
            asset = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        translations = _translations()
        payload = {
            "surah": asset["surah"],
            "name_ar": asset["name_ar"],
            "name_translit": asset["name_translit"],
            "ayahs": [
                {"words": words, "fr": translations.get((surah, ayah))}
                for ayah, words in enumerate(asset["ayahs"], start=1)
            ],
        }
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        etag = f'"{hashlib.sha256(body).hexdigest()}"'
        result = (body, etag)
        _CACHE[surah] = result
        return result


def reset() -> None:
    """Clear process-local payload and translation caches (used by tests)."""
    global _TRANSLATIONS
    with _LOCK:
        _CACHE.clear()
        _TRANSLATIONS = None
