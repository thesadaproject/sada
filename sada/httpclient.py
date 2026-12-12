"""The one HTTP client of the project: httpx, with the project's defaults.

Every outgoing call of the code goes through here. Redirects are not followed unless the caller asks for it: the
internal calls carry a token that must never reach another host. The tests of the callers inject a fake `fetch`
or `post`; the tests of this module run against a local server.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

USER_AGENT = "sada/1.0"  # urllib's own "Python-urllib" is refused by some providers (Cloudflare answers 403)

#: What the JSON helpers accept as an answer, in bytes: a runaway server must not fill the memory of a live.
DEFAULT_LIMIT = 64 * 1024


class ResponseTooLarge(ValueError):
    """The answer is bigger than the caller agreed to read."""


def _headers(headers: dict[str, str] | None) -> dict[str, str]:
    return {"User-Agent": USER_AGENT, **(headers or {})}


def request_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: Any = None,
    timeout: float = 3.0,
    limit: int = DEFAULT_LIMIT,
    follow_redirects: bool = False,
) -> Any:
    """The JSON answer of `url` (`{}` for an empty one).

    `httpx.HTTPStatusError` on a 4xx/5xx (or a redirect not followed), `httpx.HTTPError` when unreachable,
    `ValueError` when the answer is too big or is not JSON."""
    response = httpx.request(
        method, url, headers=_headers(headers), json=body, timeout=timeout, follow_redirects=follow_redirects
    )
    response.raise_for_status()
    if len(response.content) > limit:
        raise ResponseTooLarge(f"answer of {len(response.content)} bytes (limit {limit})")
    return json.loads(response.content or b"{}")


def get_json(url: str, **kwargs: Any) -> Any:
    return request_json("GET", url, **kwargs)


def post_json(url: str, body: Any, **kwargs: Any) -> Any:
    return request_json("POST", url, body=body, **kwargs)


def send_json(url: str, body: Any, *, headers: dict[str, str] | None = None, timeout: float = 5.0) -> None:
    """POST of a JSON body whose answer does not matter (webhooks). Raises on a 4xx/5xx, a redirect, or when
    unreachable: the address is the operator's, the token it carries must not follow a redirect."""
    httpx.post(url, json=body, headers=_headers(headers), timeout=timeout).raise_for_status()


def get_text(url: str, *, headers: dict[str, str] | None = None, timeout: float = 15.0) -> str:
    """The body of a page (redirects followed: public pages)."""
    response = httpx.get(url, headers=_headers(headers), timeout=timeout, follow_redirects=True)
    response.raise_for_status()
    return response.text


def download(url: str, *, timeout: float = 600.0) -> bytes:
    """The bytes of a file at a fixed address (redirects followed: the hosts of the downloads are ours to trust)."""
    response = httpx.get(url, headers=_headers(None), timeout=timeout, follow_redirects=True)
    response.raise_for_status()
    return response.content


def is_up(url: str, timeout: float = 3.0) -> bool:
    """True when `url` answers 200."""
    try:
        return httpx.get(url, headers=_headers(None), timeout=timeout).status_code == 200
    except httpx.HTTPError:
        return False
