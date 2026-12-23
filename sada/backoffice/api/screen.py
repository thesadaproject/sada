"""Sada Screen: the receivers' own routes, the console's “Screens” page, and the one-click approval from a studio.

Three kinds of caller, three kinds of door:

* public, rate-limited, nothing to steal: `screen/pair/start`, `screen/pair/poll`;
* the paired screen, with its `sscr_` credential as a bearer (`ScreenDep`): `state` (also its heartbeat), the
  programme over WHEP or HLS, or straight from the mosque's Studio (`screen/direct`), `unpair`. The relay path always comes from the screen's mosque, never from the
  request. Nothing else of the back office accepts this credential, and these routes accept nothing else;
* a signed-in person who manages the live (administrator or manager with the `live` right): `screen/devices…`,
  always on the session's mosque; and a paired Sada Studio (`sdev_`), which sees and approves the screens asking
  to join its mosque from its own network (`studio/screens/…`).

Every refusal is `{error, code}`. See docs/screen-receiver.md for the exact contract.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy import select

from ...i18n import _
from .. import (
    captions_live,
    captions_remote,
    db,
    live,
    live_watch,
    orm,
    recitation_live,
    screen_devices,
    studio_devices,
    studio_direct,
    studio_incidents,
    studio_publisher,
)
from ..context import ConnDep, Ctx, CtxDep
from ..models import ScreenDevice, ScreenPairing
from ..studio_auth import DeviceDep
from ..throttle import SlidingWindow, capped_body, client_ip, sdp_of

router = APIRouter()

MAX_SDP = live_watch.MAX_SDP
ICE_TYPE = live_watch.ICE_TYPE
NO_STORE = {"Cache-Control": "no-store"}
_HINT = re.compile(r"^[a-z0-9][a-z0-9_-]{0,79}$")

_start_limit = SlidingWindow(10, 60.0)  # new pairings per minute and address
_poll_limit = SlidingWindow(30, 60.0)
_approve_limit = SlidingWindow(10, 60.0)  # guesses of a code per minute and account
_direct_limit = SlidingWindow(20, 60.0)  # direct offers per minute and screen


def reset() -> None:
    """For tests: forget the counters and the caches."""
    global _start_limit, _poll_limit, _approve_limit, _direct_limit
    _direct_limit = SlidingWindow(20, 60.0)
    studio_direct.reset()
    _start_limit, _poll_limit, _approve_limit = (
        SlidingWindow(10, 60.0),
        SlidingWindow(30, 60.0),
        SlidingWindow(10, 60.0),
    )
    screen_devices.reset()
    captions_remote.reset()


def _err(status: int, code: str, message: str, **headers) -> JSONResponse:
    return JSONResponse({"error": message, "code": code}, status_code=status, headers=NO_STORE | headers)


def _too_many(wait: float) -> JSONResponse:
    return _err(429, "rate_limited", _("too many requests"), **{"Retry-After": str(int(wait) + 1)})


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 — empty or unreadable body
        return {}
    return body if isinstance(body, dict) else {}


# ------------------------------------------------------------------ who is calling: a paired screen


@dataclass
class Screen:
    conn: object
    screen: dict
    mosque: dict
    ip: str | None

    @property
    def path(self) -> str:
        """Relay path of the programme of the screen's mosque."""
        return live_watch.path_of(self.conn, self.mosque, "program") or ""

    def audit(self, action: str, **details) -> None:
        details.setdefault("ecran", self.screen["name"])
        db.audit(self.conn, self.mosque["id"], None, action, "ecran", self.screen["id"], ip=self.ip, **details)


def _ip(request: Request) -> str | None:
    return client_ip(request) if request.client else None


def get_screen(request: Request, conn: ConnDep) -> Screen:
    scr, mosque = screen_devices.authenticate(conn, request.headers.get("authorization"))
    return Screen(conn, scr, mosque, _ip(request))


def get_screen_heartbeat(request: Request, conn: ConnDep) -> Screen:
    ip = _ip(request)
    scr, mosque = screen_devices.authenticate(
        conn, request.headers.get("authorization"), ip, request.headers.get("user-agent"), heartbeat=True
    )
    return Screen(conn, scr, mosque, ip)


ScreenDep = Annotated[Screen, Depends(get_screen)]
ScreenBeatDep = Annotated[Screen, Depends(get_screen_heartbeat)]


# ------------------------------------------------------------------ pairing (public)


@router.post("/screen/pair/start")
async def pair_start(request: Request, conn: ConnDep):
    wait = _start_limit.hit(client_ip(request))
    if wait:
        return _too_many(wait)
    body = await _json(request)
    hint = str(body.get("mosque_hint") or "").strip().lower()
    out = studio_devices.start_pairing(
        conn,
        client_ip(request),
        str(body.get("name") or ""),
        kind=studio_devices.SCREEN,
        mosque_hint=hint if _HINT.match(hint) else "",
    )
    return JSONResponse(out, headers=NO_STORE)


@router.post("/screen/pair/poll")
async def pair_poll(request: Request, conn: ConnDep):
    wait = _poll_limit.hit(client_ip(request))
    if wait:
        return _too_many(wait)
    body = await _json(request)
    status, out = studio_devices.poll(conn, str(body.get("device_code") or ""), kind=studio_devices.SCREEN)
    if status != 200:
        out = out | {"error": out.pop("message", ""), "code": out["status"]}
    return JSONResponse(out, status_code=status, headers=NO_STORE)


# ------------------------------------------------------------------ the screen itself


@router.get("/screen/state")
def state(s: ScreenBeatDep):
    """What the screen shows now, and its heartbeat. Polled every `poll_s` seconds."""
    on, since = screen_devices.programme(s.conn, s.mosque)
    if not on:
        screen_devices.forget_sessions(s.conn, s.screen)
        studio_direct.close(s.mosque["id"], s.screen["id"])
    elif studio_direct.alive(s.mosque["id"], s.screen["id"]):
        screen_devices.watched(s.conn, s.screen)  # a direct picture sends nothing else through the back office
    return JSONResponse(screen_devices.state(s.screen, s.mosque, on, since), headers=NO_STORE)


@router.get("/screen/recitation")
def recitation_position(s: ScreenDep):
    """The current numeric Qur'an position, if enabled and the programme is live."""
    on, _since = screen_devices.programme(s.conn, s.mosque)
    enabled = screen_devices.recitation_enabled(s.conn, s.mosque["id"])
    current = recitation_live.current(s.mosque["id"]) if enabled and on else None
    return JSONResponse(
        {
            "enabled": enabled,
            "live": on,
            "position": current["position"] if current else None,
            "age_ms": current["age_ms"] if current else None,
        },
        headers=NO_STORE,
    )


@router.get("/screen/captions")
def captions(s: ScreenDep, after: Annotated[int, Query(ge=0)] = 0):
    """French captions of the khutba newer than `after`, if enabled and the programme is live."""
    on, _since = screen_devices.programme(s.conn, s.mosque)
    enabled = screen_devices.captions_enabled(s.conn, s.mosque["id"])
    seq, segments = captions_live.current(s.mosque["id"], after)
    return JSONResponse(
        {
            "enabled": enabled,
            "live": on,
            # false as soon as another scene than the khutba is on air: the screen takes its subtitles off
            "khutba": on and not captions_live.elsewhere(s.mosque["id"]),
            "lang": "fr",
            "seq": seq,
            "segments": segments if enabled and on else [],
        },
        headers=NO_STORE,
    )


@router.post("/screen/whep")
async def whep_offer(request: Request, s: ScreenDep):
    """Reads the programme of the screen's mosque (WHEP): `404` while there is none, `502` when the relay fails."""
    path = s.path
    if not path:
        return _err(404, "offline", _("No live right now."))
    sdp = await request.body()
    if not sdp or len(sdp) > MAX_SDP:
        return _err(400, "bad_offer", _("bad offer"))
    try:
        status, answer, session = await live_watch.whep_offer(path, sdp)
    except live_watch.RelayUnavailable:
        return _err(502, "relay_unavailable", _("relay unavailable"))
    if status != 201 or not session:
        if status in (400, 404):  # nothing is published on this path right now
            return _err(404, "offline", _("No live right now."))
        return _err(502, "relay", _("The relay refused the reading."))
    added = await run_in_threadpool(screen_devices.add_session, s.conn, s.screen, session)
    if not added:
        await _close_sessions(path, [session])
        return _err(401, "revoked", _("this screen has been removed by the mosque"))
    return Response(
        answer,
        status_code=201,
        media_type="application/sdp",
        headers={"Location": f"/api/v1/screen/whep/{session}", "Accept-Patch": ICE_TYPE} | NO_STORE,
    )


def _own_session(s: Screen, session: str) -> bool:
    """Only the sessions this screen opened: another screen's (even of the same mosque) is not found."""
    return bool(live_watch.WHEP_SESSION.match(session)) and session in screen_devices.sessions(s.screen)


@router.patch("/screen/whep/{session}")
async def whep_ice(session: str, request: Request, s: ScreenDep):
    if not _own_session(s, session):
        return _err(404, "not_found", _("not found"))
    ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if ctype != ICE_TYPE:
        return _err(415, "unsupported", _("unsupported content type"))
    body = await request.body()
    if len(body) > MAX_SDP:
        return _err(400, "bad_request", _("bad request"))
    try:
        status = await live_watch.whep_patch(s.path, session, body, ICE_TYPE)
    except live_watch.RelayUnavailable:
        return _err(502, "relay_unavailable", _("relay unavailable"))
    if status == 404:
        return _err(404, "not_found", _("not found"))
    if status not in (200, 204):
        return _err(502, "relay", _("The relay refused the reading."))
    await run_in_threadpool(screen_devices.watched, s.conn, s.screen)
    return Response(status_code=204)


@router.delete("/screen/whep/{session}")
async def whep_close(session: str, s: ScreenDep):
    if not _own_session(s, session):
        return Response(status_code=204)  # already closed (or never this screen's): nothing to do
    try:
        await live_watch.whep_close(s.path, session)
    except live_watch.RelayUnavailable:
        pass  # the relay is gone, and the session with it
    await run_in_threadpool(screen_devices.drop_session, s.conn, s.screen, session)
    return Response(status_code=204)


@router.get("/screen/hls/{name}")
async def hls(name: str, s: ScreenDep, session: str | None = None):
    """The relay's HLS files of the programme (fallback when WebRTC does not get through)."""
    path = s.path
    if not path or not live_watch.HLS_FILE.match(name):
        return _err(404, "offline", _("No live right now."))
    try:
        status, body, ctype = await live_watch.hls_file(path, name, session)
    except live_watch.RelayUnavailable:
        return _err(502, "relay_unavailable", _("relay unavailable"))
    if status != 200:
        return _err(404, "offline", _("No live right now."))
    await run_in_threadpool(screen_devices.watched, s.conn, s.screen)
    return Response(body, media_type=ctype, headers=NO_STORE)


def _direct_studio(request: Request) -> tuple[dict, dict, int | None]:
    """(screen, mosque, Studio device that can serve it now or None). Opens and closes its own connection."""
    conn = db.connect(request.app.state.db_path)
    try:
        scr, mosque = screen_devices.authenticate(conn, request.headers.get("authorization"))
        device = studio_direct.available(mosque["id"])
        if (
            device is None
            or not screen_devices.programme(conn, mosque)[0]  # not live, or a rehearsal
            or live.status_cached(mosque, ttl=2.0).get("compositing") != "studio"
            or studio_publisher.device_publishing(conn, mosque, device) is False
        ):
            device = None
        return scr, mosque, device
    finally:
        conn.close()


@router.post("/screen/direct")
async def direct_offer(request: Request):
    """The picture straight from the mosque's Studio, on their network: only the SDP texts go through here.

    No `ScreenDep`: it would keep a database connection while the Studio answers."""
    scr, mosque, device = await run_in_threadpool(_direct_studio, request)
    wait = _direct_limit.hit(f"s{scr['id']}")
    if wait:
        return _too_many(wait)
    _body, sdp = sdp_of(await capped_body(request, 2 * studio_direct.MAX_SDP), studio_direct.MAX_SDP)
    if sdp is None:
        return _err(400, "bad_offer", _("bad offer"))
    try:
        if device is None:
            raise studio_direct.Unavailable
        session, answer = await studio_direct.ask(mosque["id"], device, scr["id"], sdp)
    except studio_direct.Unavailable:
        return _err(409, "unavailable", _("No Sada Studio can send its picture directly."))
    except studio_direct.NoAnswer:
        return _err(504, "timeout", _("Sada Studio did not answer."))
    return JSONResponse({"session": session, "sdp": answer}, headers=NO_STORE)


@router.delete("/screen/direct/{session}")
def direct_close(session: str, s: ScreenDep):
    studio_direct.close(s.mosque["id"], s.screen["id"], session)  # another screen's session is left alone
    return Response(status_code=204)


async def _close_sessions(path: str, sessions: list[str]) -> None:
    for session in sessions:
        try:
            await live_watch.whep_close(path, session)
        except live_watch.RelayUnavailable:
            return  # the relay is gone, and its sessions with it


@router.post("/screen/unpair")
async def unpair(s: ScreenDep):
    """The screen forgets its mosque by itself: same effect as a removal from the console, journaled as such."""
    open_sessions = screen_devices.sessions(s.screen)
    screen_devices.revoke(s.conn, s.screen, None)
    studio_direct.close(s.mosque["id"], s.screen["id"])
    await _close_sessions(s.path, open_sessions)
    s.audit("ecran.desappaire")
    return JSONResponse({"unpaired": True}, headers=NO_STORE)


# ------------------------------------------------------------------ console


def _manage(ctx: Ctx, write: bool = False) -> JSONResponse | None:
    """The Screens page is for the people who drive the live: the `live` right, as administrator or manager."""
    if write and not ctx.csrf_ok():
        return _err(403, "csrf", _("access denied"))
    if not studio_incidents.can_manage(ctx.user):
        db.audit(
            ctx.conn,
            ctx.mosque["id"],
            ctx.user["id"],
            "acces.refuse",
            ip=ctx.ip,
            chemin=ctx.request.url.path,
            droit="live",
        )
        return _err(403, "forbidden", _("access denied"))
    return None


def _screen_of(ctx: Ctx, sid: int) -> dict | None:
    """A screen of the session's mosque (never another mosque's), not removed."""
    scr = orm.first(ctx.conn, ScreenDevice, id=sid, mosque_id=ctx.mosque["id"])
    return scr if scr and not scr["revoked_at"] else None


def _not_found() -> JSONResponse:
    return _err(404, "not_found", _("This screen does not exist (or was removed)."))


@router.get("/screen/devices")
def devices(ctx: CtxDep):
    if (refused := _manage(ctx)) is not None:
        return refused
    now = time.time()
    rows = orm.rows(
        ctx.conn,
        select(ScreenDevice)
        .where(ScreenDevice.mosque_id == ctx.mosque["id"], ScreenDevice.revoked_at.is_(None))
        .order_by(ScreenDevice.id),
    )
    on = screen_devices.programme(ctx.conn, ctx.mosque)[0] if rows else False
    return JSONResponse({"screens": [screen_devices.public(r, now, on) for r in rows]}, headers=NO_STORE)


def _one(conn, sid: int) -> dict:
    return screen_devices.public(orm.first(conn, ScreenDevice, id=sid), time.time())


@router.post("/screen/devices/pair")
async def device_pair(ctx: CtxDep):
    if (refused := _manage(ctx, write=True)) is not None:
        return refused
    body = await ctx.raw_body()
    wait = _approve_limit.hit(f"u{ctx.user['id']}")
    if wait:
        return _too_many(wait)
    try:
        dev = studio_devices.approve(
            ctx.conn,
            ctx.mosque,
            ctx.user,
            str(body.get("user_code") or ""),
            str(body.get("name") or ""),
            kind=studio_devices.SCREEN,
        )
    except studio_devices.PairingError as e:
        db.audit(
            ctx.conn,
            ctx.mosque["id"],
            ctx.user["id"],
            "ecran.appairage.refuse",
            "mosque",
            ctx.mosque["id"],
            ip=ctx.ip,
            motif=e.code,
        )
        return _err(e.status, e.code, e.message)
    db.audit(
        ctx.conn, ctx.mosque["id"], ctx.user["id"], "ecran.appaire", "ecran", dev["id"], ip=ctx.ip, nom=dev["name"]
    )
    return JSONResponse({"screen": _one(ctx.conn, dev["id"])}, headers=NO_STORE)


@router.patch("/screen/devices/{sid}")
async def device_change(sid: int, ctx: CtxDep):
    if (refused := _manage(ctx, write=True)) is not None:
        return refused
    body = await ctx.raw_body()
    scr = _screen_of(ctx, sid)
    if scr is None:
        return _not_found()
    try:
        changed, before = screen_devices.change(ctx.conn, scr, body)
    except screen_devices.Refused as e:
        return _err(e.status, e.code, e.message)
    if changed:
        db.audit(
            ctx.conn,
            ctx.mosque["id"],
            ctx.user["id"],
            "ecran.modifie",
            "ecran",
            sid,
            ip=ctx.ip,
            avant=before,
            apres=changed,
        )
    return JSONResponse({"screen": _one(ctx.conn, sid)}, headers=NO_STORE)


@router.post("/screen/devices/{sid}/revoke")
async def device_revoke(sid: int, ctx: CtxDep):
    if (refused := _manage(ctx, write=True)) is not None:
        return refused
    scr = _screen_of(ctx, sid)
    if scr is None:
        return _not_found()
    open_sessions = screen_devices.sessions(scr)
    screen_devices.revoke(ctx.conn, scr, ctx.user["id"])
    studio_direct.close(ctx.mosque["id"], sid)
    await _close_sessions(live_watch.path_of(ctx.conn, ctx.mosque, "program") or "", open_sessions)
    db.audit(
        ctx.conn,
        ctx.mosque["id"],
        ctx.user["id"],
        "ecran.revoque",
        "ecran",
        sid,
        ip=ctx.ip,
        nom=scr["name"],
        sessions_fermees=len(open_sessions),
    )
    return JSONResponse({"revoked": True}, headers=NO_STORE)


# ------------------------------------------------------------------ one-click approval from a paired studio
# A receiver that found the mosque's Sada Studio on its network starts its pairing with `mosque_hint`. The studio of
# that mosque, calling from the same public address (same network, same NAT), sees it and may approve it. Anything
# else is invisible to the studio: another mosque's screens, another network's, a pairing that is no longer pending.


def _visible(a, p: dict | None) -> bool:
    return bool(p and a.ip and p["mosque_hint"] == a.mosque["slug"] and p["ip"] == a.ip)


@router.get("/studio/screens/pending")
def studio_screens_pending(a: DeviceDep):
    now = time.time()
    if not a.ip:
        return JSONResponse({"pending": []}, headers=NO_STORE)
    rows = orm.rows(
        a.conn,
        select(ScreenPairing)
        .where(
            ScreenPairing.status == "pending",
            ScreenPairing.expires_at > now,
            ScreenPairing.mosque_hint == a.mosque["slug"],
            ScreenPairing.ip == a.ip,
        )
        .order_by(ScreenPairing.created_at),
    )
    pending = [
        {
            "id": p["id"],
            "user_code": studio_devices.show_code(p["user_code"]) if p["user_code"] else "",
            "name": p["suggested_name"],
            "requested_at": screen_devices._iso(p["created_at"]),
        }
        for p in rows
    ]
    return JSONResponse({"pending": pending}, headers=NO_STORE)


def _pairing_for_studio(a, pid: int) -> tuple[dict | None, JSONResponse | None]:
    p = orm.first(a.conn, ScreenPairing, id=pid)
    if not _visible(a, p):
        return None, _err(404, "unknown", _("No screen is waiting with this number on this network."))
    if p["status"] != "pending":
        return None, _err(409, "already_used", _("This code has already been used."))
    if p["expires_at"] <= time.time():
        return None, _err(410, "expired", _("The code has expired: start the pairing again."))
    return p, None


@router.post("/studio/screens/{pid}/approve")
async def studio_screen_approve(pid: int, request: Request, a: DeviceDep):
    body = await _json(request)
    p, refused = _pairing_for_studio(a, pid)
    if refused is not None:
        return refused
    try:
        dev = studio_devices.attach(
            a.conn, a.mosque, None, p, str(body.get("name") or ""), time.time(), studio_devices.SCREEN
        )
    except studio_devices.PairingError as e:
        return _err(e.status, e.code, e.message)
    db.audit(
        a.conn,
        a.mosque["id"],
        None,
        "ecran.appaire",
        "ecran",
        dev["id"],
        ip=a.ip,
        nom=dev["name"],
        par=f"appareil {a.device['name']}",
        appareil_id=a.device["id"],
    )
    return JSONResponse({"screen": _one(a.conn, dev["id"])}, headers=NO_STORE)


@router.post("/studio/screens/{pid}/reject")
async def studio_screen_reject(pid: int, a: DeviceDep):
    p, refused = _pairing_for_studio(a, pid)
    if refused is not None:
        return refused
    won = a.conn.execute(
        ScreenPairing.__table__.update()
        .where(ScreenPairing.id == pid, ScreenPairing.status == "pending")
        .values(status="rejected", user_code="")
    ).rowcount
    orm.done(a.conn)
    if won != 1:
        return _err(409, "already_used", _("This code has already been used."))
    db.audit(
        a.conn,
        a.mosque["id"],
        None,
        "ecran.appairage.refuse",
        "mosque",
        a.mosque["id"],
        ip=a.ip,
        motif="rejected",
        par=f"appareil {a.device['name']}",
        appareil_id=a.device["id"],
    )
    return JSONResponse({"rejected": True}, headers=NO_STORE)
