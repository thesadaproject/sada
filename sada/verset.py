"""The recited verse, drawn by the engine (bottom panel of the live picture).

The live recitation tracker runs in Sada Studio, which sends only a numeric position (`surah`, `ayah`,
`word`) to the back office, never audio or text. This module turns that position into the picture the
engine composites: the whole verse in Uthmani script, the word being recited in gold, and the French
translation when the mosque asked for it.

The geometry follows the on-air subtitle of the Studio (2 lines of Arabic at most, then the translation),
scaled from a 1280x720 base like every other scene.
"""

from __future__ import annotations

import functools
import json
import logging
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .scenes import ARABIC, ARABIC_B, GOLD, IVORY, IVORY_DIM, SANS, SERIF

log = logging.getLogger("sada")

_ROOT = Path(__file__).resolve().parents[1]
_PATHS = (_ROOT / "web" / "public" / "quran", _ROOT / "web" / "dist" / "quran")

PANEL = (10, 26, 20, 236)  # night green, a little translucent
MAX_ARABIC_LINES = 2


@functools.lru_cache(maxsize=64)
def _surah_ayahs(surah: int) -> tuple[tuple[str, ...], ...]:
    """The words of every ayah of a surah, as the screens and the Studio read them."""
    for folder in _PATHS:
        path = folder / f"{surah}.json"
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                return tuple(tuple(ayah) for ayah in data["ayahs"])
            except (ValueError, KeyError, TypeError) as e:  # noqa: BLE001 — an unreadable asset draws no verse
                log.warning("verse: surah %s unreadable: %s", surah, e)
                return ()
    return ()


@functools.lru_cache(maxsize=4096)
def _french(surah: int, ayah: int) -> str | None:
    """Hamidullah's translation, or None when the edition is not installed (the verse is shown alone)."""
    try:
        from .pipeline.quran import load_verses

        for verse in load_verses():
            if verse.get("surah") == surah and verse.get("ayah") == ayah:
                return verse.get("fr")
    except Exception:  # noqa: BLE001 — the translation is optional, never a reason to draw nothing
        pass
    return None


def words(surah: int, ayah: int) -> list[str]:
    """The words of one ayah (empty when the surah's asset is missing)."""
    ayahs = _surah_ayahs(surah)
    if 1 <= ayah <= len(ayahs):
        return list(ayahs[ayah - 1])
    return []


def reset() -> None:
    """Forget the caches (tests, and a re-import of the Qur'an assets)."""
    _surah_ayahs.cache_clear()
    _french.cache_clear()


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_w: float) -> list[str]:
    """Greedy wrap of a translation, measured with the very font that draws it."""
    out: list[str] = []
    line = ""
    for word in text.split():
        candidate = f"{line} {word}".strip()
        if line and draw.textlength(candidate, font=font) > max_w:
            out.append(line)
            line = word
        else:
            line = candidate
    if line:
        out.append(line)
    return out


def render(
    position: dict | None,
    width: int,
    height: int,
    translation: bool = True,
) -> Image.Image | None:
    """The verse panel as a transparent `width`x`height` layer, or None when there is nothing to draw.

    `position` is the numeric recitation position `{surah, ayah, word}`; `translation` says whether the
    mosque shows the French line (`recitation_translation` = `ar_fr`).
    """
    if not isinstance(position, dict):
        return None
    try:
        surah, ayah, word = int(position["surah"]), int(position["ayah"]), int(position["word"])
    except (KeyError, TypeError, ValueError):
        return None
    text = words(surah, ayah)
    if not text:
        return None
    word = max(1, min(word, len(text)))

    k = height / 720
    px = lambda v: max(1, round(v * k))  # noqa: E731 — a screen size, not a function of the class
    margin = px(48)
    box_w = width - 2 * margin
    tag_font = ImageFont.truetype(SERIF, px(19))
    arabic = ImageFont.truetype(ARABIC, px(38))
    arabic_b = ImageFont.truetype(ARABIC_B, px(38))
    french = ImageFont.truetype(SANS, px(21))

    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))

    def fitting(line_words: list[str], font) -> bool:
        return sum(probe.textlength(w, font=font, direction="rtl") for w in line_words) + px(10) * len(
            line_words
        ) <= box_w - 2 * px(24)

    # The ayah, right to left, two lines at most: the recited word's page is the one shown.
    pages: list[list[tuple[int, str]]] = [[]]
    for i, w in enumerate(text, start=1):
        candidate = pages[-1] + [(i, w)]
        if not fitting([x[1] for x in candidate], arabic) and pages[-1]:
            pages.append([(i, w)])
        else:
            pages[-1] = candidate
    page_at = next((n for n, page in enumerate(pages) if any(i == word for i, _ in page)), 0)
    lines = pages[page_at : page_at + MAX_ARABIC_LINES]
    if not lines:
        return None

    fr_lines = _wrap(probe, _french(surah, ayah) or "", french, box_w - 2 * px(24)) if translation else []
    fr_lines = fr_lines[:2]
    tag = _tag(surah, ayah)

    line_h = px(52)
    panel_h = px(26) + px(30) + len(lines) * line_h + (len(fr_lines) * px(30) + px(10) if fr_lines else 0) + px(24)
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    top = height - px(56) - panel_h
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([margin, top, margin + box_w, top + panel_h], radius=px(10), fill=PANEL)
    d.rectangle([margin, top, margin + px(4), top + panel_h], fill=GOLD)

    d.text((margin + box_w - px(24), top + px(22)), tag, font=tag_font, fill=IVORY_DIM, anchor="ra")
    y = top + px(26) + px(30)
    for line in lines:
        x = margin + box_w - px(24)
        for i, w in line:
            font = arabic_b if i == word else arabic
            fill = GOLD if i == word else IVORY
            d.text((x, y + line_h - px(12)), w, font=font, fill=fill, anchor="rs", direction="rtl")
            x -= probe.textlength(w, font=font, direction="rtl") + px(10)
        y += line_h
    for line in fr_lines:
        d.text((margin + px(24), y + px(8)), line, font=french, fill=IVORY_DIM, anchor="la")
        y += px(30)
    return img


def _tag(surah: int, ayah: int) -> str:
    """`Sourate An-Najm · 53:3`, the name the screens show."""
    try:
        from .surahs import SURAHS

        name = next((f"Sourate {s[2]}" for s in SURAHS if s[0] == surah), f"Sourate {surah}")
    except Exception:  # noqa: BLE001 — a name is a comfort, never a reason to draw nothing
        name = f"Sourate {surah}"
    return f"{name} · {surah}:{ayah}"
