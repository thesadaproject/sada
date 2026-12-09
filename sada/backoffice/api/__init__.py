"""Versioned JSON API (`/api/v1`): everything the React front does.

Reads and writes go through here; the access rules are the back-office's (Ctx.require),
not a second matrix. Writes require the session token in the `X-CSRF` header.

One router per domain: this module only assembles them and exposes the shared request context
(`sada.backoffice.context`) and the shared response shapes (`common`).
"""

from __future__ import annotations

import os

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from ..context import PRE_COOKIE, ConnDep, Ctx, CtxDep
from . import (
    agenda,
    audit,
    clips,
    dashboard,
    habillage,
    internal,
    platform,
    prayer,
    public,
    publications,
    regie,
    screen,
    search,
    sermons,
    session,
    settings,
    studio,
    users,
)
from .common import PERMISSIONS

__all__ = ["router", "Ctx", "CtxDep", "ConnDep", "PRE_COOKIE", "PERMISSIONS"]

router = APIRouter(prefix="/api/v1", tags=["api"], include_in_schema=False)

for _module in (
    session,
    sermons,
    search,
    habillage,
    clips,
    dashboard,
    regie,
    publications,
    settings,
    prayer,
    public,
    platform,
    audit,
    users,
    agenda,
    studio,
    screen,
    internal,
):
    router.include_router(_module.router)


@router.get("/health")
def health():
    return JSONResponse({"ok": True, "version": os.environ.get("SADA_VERSION", "dev")})
