"""Live overlays (QR code, banner, logo, verse): their defaults and the validation of an update."""

from __future__ import annotations

from .i18n import _

# Live overlays (independent of the active scene): QR code, lower-third banner, mosque logo,
# and live recitation verse banner (state owned here; tracked and drawn by Sada Studio only).
OVERLAY_KINDS = ("qr", "banner", "logo", "verse")
OVERLAY_CORNERS = ("tl", "tr", "bl", "br")
OVERLAY_URL_MAX = 512
OVERLAY_LABEL_MAX = 60
OVERLAY_TITLE_MAX = 120
OVERLAY_SUBTITLE_MAX = 160


def default_overlays() -> dict[str, dict]:
    return {
        "qr": {"visible": False, "url": "", "label": "", "corner": "tr"},
        "banner": {"visible": False, "title": "", "subtitle": ""},
        "logo": {"visible": False},
        "verse": {"visible": False},
    }


def normalize_overlay(kind: str, patch: dict, current: dict | None = None) -> dict:
    """Validate and merge a partial overlay update. Raises ValueError on bad input."""
    if kind not in OVERLAY_KINDS:
        raise ValueError(_("unknown overlay: {kind}", kind=kind))
    if not isinstance(patch, dict):
        raise ValueError(_("an overlay object is expected"))
    base = dict(default_overlays()[kind])
    if isinstance(current, dict):
        base.update({k: current[k] for k in base if k in current})
    if "visible" in patch:
        base["visible"] = bool(patch["visible"])
    if kind == "qr":
        if "url" in patch:
            url = str(patch["url"] or "").strip()
            if len(url) > OVERLAY_URL_MAX:
                raise ValueError(_("QR code URL is too long"))
            if url and (not url.startswith("https://") or len(url) <= 8 or any(ch.isspace() for ch in url)):
                raise ValueError(_("QR code URL must start with https://"))
            base["url"] = url
        if "label" in patch:
            base["label"] = str(patch["label"] or "").strip()[:OVERLAY_LABEL_MAX]
        if "corner" in patch:
            corner = str(patch["corner"] or "").strip().lower()
            if corner not in OVERLAY_CORNERS:
                raise ValueError(_("invalid corner: {corner}", corner=corner))
            base["corner"] = corner
        if base["visible"] and not base["url"]:
            raise ValueError(_("QR code URL must start with https://"))
    elif kind == "banner":
        if "title" in patch:
            base["title"] = str(patch["title"] or "").strip()[:OVERLAY_TITLE_MAX]
        if "subtitle" in patch:
            base["subtitle"] = str(patch["subtitle"] or "").strip()[:OVERLAY_SUBTITLE_MAX]
        if base["visible"] and not base["title"]:
            raise ValueError(_("banner title is required"))
    return base
