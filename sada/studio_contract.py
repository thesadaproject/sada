"""What Sada Studio must reproduce exactly, written as data: `contract/studio.json`.

The studio composes the picture itself, so it holds its own copy of these constants. Here the file is generated from
the engine's code; in sada-studio a copy of it is tested against the studio's code, and its CI compares that copy
with the one of this repository. A change on one side only is therefore seen before a mosque sees it on air.

    python -m sada.studio_contract    # after changing one of these values, then commit the file
"""

from __future__ import annotations

import json
from pathlib import Path

from . import transitions
from .backoffice import db, gabarit
from .scenes import SCENES, _countdown, scene_kind
from .surahs import SURAHS

PATH = Path(__file__).resolve().parent.parent / "contract" / "studio.json"

_COUNTDOWN_S = (-5, 0, 59, 60, 299, 3599, 3600, 3909, 86399, 86400, 86459, 280859)
#: Instants of the entrance; none falls on a half tenth of a pixel, which Python and JavaScript round differently.
_TAUS_S = (0.0, 0.1, 0.35, 0.4, 0.5, 0.75, 0.8, 1.0)
#: Tanzil's "open" tanween (tanween + small meem) and the character shown instead; the last ones stay as they are.
_DISPLAY_WORD = (
    ("\u062f\u064b\u06ed\u0649", "\u062f\u08f0\u0649"),
    ("\u0629\u064c\u06ed", "\u0629\u08f1"),
    ("\u0621\u064d\u06e2", "\u0621\u08f2"),
    ("\u0645\u064c\u06e2", "\u0645\u064c\u06e2"),
    ("\u0639\u064b\u06e2\u0627", "\u0639\u064b\u06e2\u0627"),
    ("\u062c\u064d\u06ed", "\u062c\u064d\u06ed"),
)
_SLUGS_REFUSED = ("", "Mosquee", "ma_mosquee", "ma mosquee", "mosqu\u00e9e", "a/b", "a?b=1", "a" * (db.SLUG_MAX + 1))


def _entrance(full: bool) -> list[dict[str, float]]:
    """The incoming scene over time: opacity and slide (720p pixels), a full screen after another or a banner."""
    plan = transitions.plan("a", old_full=full, new_full=full)
    rows = ((tau, plan.values(tau)) for tau in _TAUS_S)
    return [{"t": tau, "alpha": round(v["a_b"], 6), "dx": v["x_b"], "dy": v["y_b"]} for tau, v in rows]


def build() -> dict:
    return {
        "template": {
            "screens": list(gabarit.ECRANS),
            "banners": list(gabarit.BANDEAUX),
            "variables": list(gabarit.VARIABLES),
        },
        "scene_kinds": {scene: scene_kind(scene) for scene in SCENES},
        "countdown": [{"seconds": s, "text": _countdown(s)} for s in _COUNTDOWN_S],
        "transition": {
            "modes": list(transitions.TRANSITIONS),
            "out_s": transitions.OUT_DUR,
            "background_s": transitions.FOND_DUR,
            "in_start_s": transitions.IN_START,
            "in_s": transitions.IN_DUR,
            "total_s": round(transitions.TOTAL, 6),
            "slide_x": transitions.SLIDE_X,
            "slide_y": transitions.SLIDE_Y,
            "enter_banner": _entrance(full=False),
            "enter_full": _entrance(full=True),
        },
        "slug": {"accepted": ["dev", "ma-mosquee", "mosquee-2", "a" * db.SLUG_MAX], "refused": list(_SLUGS_REFUSED)},
        "display_word": [{"word": w, "shown": shown} for w, shown in _DISPLAY_WORD],
        "surahs": [list(row) for row in SURAHS],
    }


def text() -> str:
    data = build()
    surahs = data.pop("surahs")
    head = json.dumps(data, ensure_ascii=False, indent=2)
    rows = ",\n".join("    " + json.dumps(row, ensure_ascii=False) for row in surahs)  # one line per surah
    return f'{head[:-2]},\n  "surahs": [\n{rows}\n  ]\n}}\n'


if __name__ == "__main__":
    PATH.write_text(text(), encoding="utf-8")
    print(PATH)
