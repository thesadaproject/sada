"""Live destinations, read from the back office at start-up.

The addresses and their keys live in the interface, not on the orchestrator's side and not in this
repository. At start-up the orchestrator asks the internal endpoint for the enabled destinations; the
local setting (`--rtmp-urls`, SADA_RTMP_URLS, JSON file) only remains as a fallback for a demo or a
machine without a back office. Any failure leaves the local setting in place: the live never depends on
the back office being up.
"""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlencode

from .i18n import _

Fetch = Callable[[str, str], dict]


def from_backoffice(
    backoffice_url: str, api_port: int, fetch: Fetch | None = None, log: Callable[[str], None] = lambda _m: None
) -> list[str]:
    """Enabled destinations saved in the interface; empty list when there is nothing or on failure."""
    if not backoffice_url:
        return []
    from .backoffice.internal import fetch_json, token

    url = backoffice_url.rstrip("/") + "/api/v1/internal/live-targets?" + urlencode({"port": api_port or 0})
    try:
        data = (fetch or fetch_json)(url, token()) or {}
    except Exception as e:  # noqa: BLE001 — any failure: keep the local setting
        log(_("Live: back-office destinations unreachable ({error}) — local setting kept", error=e))
        return []
    urls = [str(u).strip() for u in (data.get("urls") or []) if str(u).strip()]
    if urls:
        log(_("Live: {count} destination(s) read from the back office", count=len(urls)))
    else:
        log(_("Live: no destination saved in the back office — local setting kept"))
    return urls
