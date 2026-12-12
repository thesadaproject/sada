"""Handshake between the two local processes (orchestrator and back-office).

The orchestrator used to read the back-office SQLite file directly to find the notification
settings: a coupling on another process's schema, plus a port heuristic to guess the mosque.
It now asks the back-office over HTTP, authenticated by a token both processes read from the same
file. Nothing leaves the machine.

The token file is created (mode 0600) by whichever process needs it first.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from pathlib import Path

from sqlalchemy import select, update

from .. import httpclient, paths
from . import orm
from .models import Mosque

HEADER = "X-Internal-Token"


AGENT_ENV = "SADA_AGENT_TOKEN"


def token(path: str | Path | None = None) -> str:
    """Token the orchestrator presents: its mosque's agent token when one is set (hosted
    back-office, `SADA_AGENT_TOKEN`), otherwise the local one, created on first use."""
    if not path and (agent := os.environ.get(AGENT_ENV, "").strip()):
        return agent
    return local_token(path)


def local_token(path: str | Path | None = None) -> str:
    """Local token shared by the two processes of one machine, never shown in an interface."""
    p = Path(path or os.environ.get("SADA_INTERNAL_TOKEN_FILE") or paths.INTERNAL_TOKEN)
    try:
        t = p.read_text().strip()
        if t:
            return t
    except FileNotFoundError:
        pass
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # atomic: two processes may race
    except FileExistsError:
        return p.read_text().strip()
    with os.fdopen(fd, "w") as f:
        f.write(secrets.token_urlsafe(32))
    return p.read_text().strip()


def fetch_json(url: str, tok: str, *, timeout: float = 3.0, limit: int = httpclient.DEFAULT_LIMIT) -> dict:
    """GET of an internal route of the back office, as the orchestrator and the other local processes make it."""
    return httpclient.get_json(url, headers={HEADER: tok}, timeout=timeout, limit=limit)


def post_json(url: str, tok: str, body: dict, *, timeout: float = 3.0) -> dict:
    """POST of a JSON body to an internal route of the back office."""
    return httpclient.post_json(url, body, headers={HEADER: tok}, timeout=timeout)


def check(given: str | None, path: str | Path | None = None) -> bool:
    """Is the token presented by the caller the local one? (constant-time comparison)"""
    return bool(given) and hmac.compare_digest(str(given), local_token(path))


def _digest(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def new_agent_token(conn, mosque_id: int) -> str:
    """New agent token for a mosque, replacing the previous one. Only its hash is kept:
    the value is shown once, to be given to the mosque's orchestrator."""
    t = "sada_" + secrets.token_urlsafe(32)
    conn.execute(update(Mosque).where(Mosque.id == mosque_id).values(agent_token_hash=_digest(t)))
    orm.done(conn)
    return t


def revoke_agent_token(conn, mosque_id: int) -> None:
    conn.execute(update(Mosque).where(Mosque.id == mosque_id).values(agent_token_hash=""))
    orm.done(conn)


def agent_mosque(conn, given: str | None) -> int | None:
    """Mosque whose agent token is `given`, or None (lookup by hash: nothing to compare in clear)."""
    if not given:
        return None
    return conn.scalar(select(Mosque.id).where(Mosque.agent_token_hash == _digest(str(given))))


def new_publish_key(conn, mosque_id: int) -> str:
    """New stream key for the mosque's OBS (replaces the previous one); only its hash is kept."""
    k = secrets.token_urlsafe(24)
    conn.execute(update(Mosque).where(Mosque.id == mosque_id).values(publish_key_hash=_digest(k)))
    orm.done(conn)
    return k


def revoke_publish_key(conn, mosque_id: int) -> bool:
    """The mosque's OBS stream key stops working at once (the Sada Studio has its own credentials). True when one
    existed."""
    had = bool(conn.scalar(select(Mosque.publish_key_hash).where(Mosque.id == mosque_id)))
    conn.execute(update(Mosque).where(Mosque.id == mosque_id).values(publish_key_hash=""))
    orm.done(conn)
    return had


def publish_allowed(conn, slug: str, key: str | None) -> bool:
    """Whether `key` is the stream key of the mosque `slug` (no key set = nobody may publish)."""
    if not slug or not key:
        return False
    h = conn.scalar(select(Mosque.publish_key_hash).where(Mosque.slug == slug))
    return bool(h) and hmac.compare_digest(h, _digest(str(key)))


def preview_publisher(conn, slug: str, token: str | None) -> dict | None:
    """The device a preview token lets publish the control room's preview of the mosque `slug`, or None.

    Only a preview token (claim `p`) of a paired, not revoked device of that very mosque, while the control
    room's request holds and the device is the one asked (`studio_preview.allowed`)."""
    from . import live_input, studio_preview, studio_token
    from .models import Device

    claims = studio_token.verify(token, slug)
    if not claims or not claims.get("p") or not claims.get("d"):
        return None
    mosque = orm.first(conn, Mosque, id=claims["m"])
    if not mosque or live_input.slug(mosque) != slug:
        return None
    dev = orm.first(conn, Device, id=claims["d"])
    if not dev or dev["revoked_at"] or dev["mosque_id"] != mosque["id"]:
        return None
    return dev if studio_preview.allowed(conn, mosque, dev) else None


def studio_publisher(conn, slug: str, token: str | None):
    """Who a studio token lets publish on the relay stream `slug`: a `studio_publisher.Who`, or None.

    The signature binds the token to a stream name; the mosque is checked again in the database, so a
    token outlives neither a renamed mosque, a deleted account nor a revoked device (refused at once, even
    inside the token's two minutes)."""
    from . import live_input, studio_token
    from .models import Device, User
    from .studio_publisher import Who

    claims = studio_token.verify(token, slug)
    if not claims or claims.get("p"):  # a preview token never publishes the live
        return None
    mosque = orm.first(conn, Mosque, id=claims["m"])
    if not mosque or live_input.slug(mosque) != slug:
        return None
    if claims.get("d"):
        dev = orm.first(conn, Device, id=claims["d"])
        if not dev or dev["revoked_at"] or dev["mosque_id"] != mosque["id"]:
            return None
        return Who("device", device_id=dev["id"], label=dev["name"])
    user = orm.first(conn, User, id=claims["u"])
    if user is None:
        return None
    return Who("regie", user_id=user["id"], label=user["display_name"] or user["username"])


def studio_publish_allowed(conn, slug: str, token: str | None) -> bool:
    """Whether `token` is a studio token issued for the mosque that owns the relay stream `slug`."""
    return studio_publisher(conn, slug, token) is not None
