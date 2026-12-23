"""Studio devices: pairing, heartbeat, manual live, and the console's “Devices” page.

Three kinds of caller, three kinds of door:

* public, rate-limited, nothing to steal: `pair/start`, `pair/poll`, the unsubscribe link of a mail;
* the paired device, with its credential as a bearer (`studio_auth.DeviceDep`): `heartbeat`, `live/start`,
  `live/stop`, `live/announce` (the studio token and WHIP routes are in `regie`);
* a signed-in person who manages the live (administrator or manager with the `live` right): the rest. The
  mosque is always the session's: a device or an incident of another mosque is simply not found.

See docs/studio-devices.md for the exact contract.
"""

from __future__ import annotations

import time

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import select

from ... import mailer, transitions
from ...i18n import _
from .. import (
    captions_settings,
    captions_studio,
    db,
    face_live,
    live,
    live_watch,
    orm,
    recitation_live,
    setup_session,
    stream_quality,
    studio_assets,
    studio_devices,
    studio_direct,
    studio_incidents,
    studio_plan,
    studio_preview,
    studio_publisher,
    studio_quran,
    studio_service,
)
from ..context import ConnDep, Ctx, CtxDep, Forbidden, Invalid, NotFound
from ..models import Device, StudioClaim, StudioRun, User
from ..studio_auth import Actor, DeviceDep, get_device_actor
from ..throttle import SlidingWindow, capped_body, client_ip, sdp_of

router = APIRouter()

HEARTBEAT_S = 30

_start_limit = SlidingWindow(10, 60.0)  # new pairings per minute and address
_poll_limit = SlidingWindow(30, 60.0)
_approve_limit = SlidingWindow(10, 60.0)  # guesses of a code per minute and account
_recitation_limit = SlidingWindow(4, 1.0)
_captions_limit = SlidingWindow(5, 1.0)
_events_limit = SlidingWindow(240, 60.0)  # a poll that answers at once must not become a storm
_answers_limit = SlidingWindow(120, 60.0)
_face_limit = SlidingWindow(4, 1.0)


def reset() -> None:
    """For tests: forget the counters."""
    global _start_limit, _poll_limit, _approve_limit, _recitation_limit, _captions_limit, _face_limit
    global _events_limit, _answers_limit
    _events_limit, _answers_limit = SlidingWindow(240, 60.0), SlidingWindow(120, 60.0)
    studio_direct.reset()
    _start_limit, _poll_limit, _approve_limit = (
        SlidingWindow(10, 60.0),
        SlidingWindow(30, 60.0),
        SlidingWindow(10, 60.0),
    )
    _recitation_limit = SlidingWindow(4, 1.0)
    _captions_limit = SlidingWindow(5, 1.0)
    _face_limit = SlidingWindow(4, 1.0)
    face_live.reset()
    recitation_live.reset()
    captions_studio.reset()


def _too_many(wait: float) -> JSONResponse:
    return JSONResponse(
        {"error": _("too many requests"), "code": "rate_limited"},
        status_code=429,
        headers={"Retry-After": str(int(wait) + 1)},
    )


async def _json(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 — empty or unreadable body
        return {}
    return body if isinstance(body, dict) else {}


# ------------------------------------------------------------------ pairing (public)


@router.post("/studio/pair/start")
async def pair_start(request: Request, conn: ConnDep):
    wait = _start_limit.hit(client_ip(request))
    if wait:
        return _too_many(wait)
    body = await _json(request)
    out = studio_devices.start_pairing(conn, client_ip(request), body.get("name", ""))
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


@router.post("/studio/pair/poll")
async def pair_poll(request: Request, conn: ConnDep):
    wait = _poll_limit.hit(client_ip(request))
    if wait:
        return _too_many(wait)
    body = await _json(request)
    status, out = studio_devices.poll(conn, str(body.get("device_code") or ""))
    return JSONResponse(out, status_code=status, headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------ heartbeat and manual live (device)


@router.post("/studio/heartbeat")
async def heartbeat(request: Request, a: DeviceDep):
    body = await _json(request)
    now = time.time()
    studio_devices.record_heartbeat(a.conn, a.device, body, now)
    a.device.update(last_seen_at=now, held_until=a.device["held_until"])
    new_credential = studio_devices.rotate_if_requested(a.conn, a.device, now)
    if new_credential:
        a.audit("studio.appareil.rotation", appareil_id=a.device["id"])
    out = studio_service.order_for(a.conn, a.mosque, a.device, now)
    cfg = studio_plan.settings(a.conn, a.mosque["id"])
    watched = studio_preview.is_watched(a.conn, a.mosque["id"], now)
    resp = out.body() | {
        "server_time": studio_plan._iso(now),
        "config": {
            "name": a.device["name"],
            "mosque": {"name": a.mosque["name"], "slug": a.mosque["slug"], "timezone": a.mosque["timezone"]},
            # faster while the web control room is open, so a request for the picture is seen within seconds
            "heartbeat_interval_s": studio_preview.FAST_HEARTBEAT_S if watched else HEARTBEAT_S,
            "start_margin_s": cfg["start_margin_s"],
            "recitation_screens": bool(a.mosque.get("recitation_screens", 0)),
            "recitation_translation": a.mosque.get("recitation_translation") or "ar_fr",
            # the khutba is captioned with the models of this computer when it can: see /studio/live/captions
            "captions_local": captions_settings.on_studio(a.mosque),
            # whether sentences will be given to translate: without it the translation model is of no use there
            "captions_translate": captions_settings.on_studio(a.mosque) and captions_settings.automatic(a.mosque),
            "token_path": "/api/v1/live/studio/token",
            "whip_path": "/api/v1/live/studio/whip",
            "stream": stream_quality.for_studio(a.conn, a.mosque["id"]),
        },
        "slots": [s.as_dict(now) for s in out.slots[:5]],
        # the control room wants this device's picture (outside a live): publish it to `preview.whip_path`
        "preview": studio_preview.for_device(a.conn, a.mosque, a.device, out.order, now),
    }
    if new_credential:
        resp["credentials"] = {"device_id": studio_devices.public_id(a.device["id"]), "device_secret": new_credential}
    return JSONResponse(resp, headers={"Cache-Control": "no-store"})


@router.get("/studio/quran/{surah}")
def quran_surah(surah: str, request: Request, a: DeviceDep):
    """Uthmani words and the optional French translation used by the live recitation subtitle."""
    try:
        number = int(surah)
    except ValueError:
        number = 0
    result = studio_quran.get(number)
    if result is None:
        raise NotFound(_("Unknown surah."))
    body, etag = result
    headers = {"ETag": etag, "Cache-Control": "private, max-age=86400"}
    if studio_assets.matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type="application/json", headers=headers)


@router.post("/studio/unpair")
async def unpair(request: Request, a: DeviceDep):
    """The device leaves the mosque by itself (“Forget this mosque” in the application): same effect as an
    administrator's revocation (credential refused at once, stream cut, manual live ended), journaled as such."""
    await _json(request)
    dev, mosque = a.device, a.mosque
    studio_devices.revoke(a.conn, dev, None)
    cut = False
    claim = orm.first(a.conn, StudioClaim, mosque_id=mosque["id"])
    if claim and claim["device_id"] == dev["id"]:
        cut = live_watch.kick(studio_publisher.path_of(mosque))
        studio_publisher.release(a.conn, mosque["id"])
        recitation_live.clear(mosque["id"])
    a.conn.execute(
        StudioRun.__table__.update()
        .where(StudioRun.device_id == dev["id"], StudioRun.ended_at.is_(None), StudioRun.origin == "manual")
        .values(ended_at=time.time())
    )
    orm.done(a.conn)
    a.audit("studio.appareil.desappaire", appareil_id=dev["id"], flux_coupe=cut)
    return JSONResponse({"unpaired": True, "stream_cut": cut}, headers={"Cache-Control": "no-store"})


def _manual(call):
    """Runs a manual command: a refusal carries its reason (409 live_active, held, no_live; 422 bad_type)."""
    try:
        out = call()
    except studio_service.Conflict as c:
        return JSONResponse(c.body, status_code=c.status)
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


@router.post("/studio/live/start")
async def live_start(request: Request, a: DeviceDep):
    body = await _json(request)
    return _manual(
        lambda: studio_service.start_manual(a.conn, a.mosque, a.device, body.get("type"), body.get("title"), a.ip)
    )


@router.post("/studio/live/stop")
async def live_stop(request: Request, a: DeviceDep):
    out = _manual(lambda: studio_service.stop(a.conn, a.mosque, a.device, a.ip))
    if out.status_code < 400:
        recitation_live.clear(a.mosque["id"])
    return out


@router.post("/studio/live/announce")
async def live_announce(request: Request, a: DeviceDep):
    body = await _json(request)
    return _manual(
        lambda: studio_service.announce(a.conn, a.mosque, a.device, body.get("type"), body.get("title"), a.ip)
    )


# ------------------------------------------------------------------ live control (device)


@router.get("/studio/regie")
def studio_regie(a: DeviceDep, setup: int = 0):
    """Control-room payload for the paired device: mosque, engine state, scenes, commands.

    `?setup=1`: the device is in setup mode, the state is the rehearsal programme's (see `setup_session`)."""
    from .regie import regie_data

    return JSONResponse(regie_data(a.conn, a.mosque, setup=bool(setup)), headers={"Cache-Control": "no-store"})


@router.get("/studio/live/status")
def live_status(a: DeviceDep, setup: int = 0):
    """Engine snapshot, flat, as the studio screen reads it (`?setup=1`: the rehearsal's, in setup mode)."""
    from .regie import live_flat

    return JSONResponse(live_flat(a.mosque, setup=bool(setup)), headers={"Cache-Control": "no-store"})


@router.post("/studio/live/command")
async def live_command(request: Request, a: DeviceDep):
    """A command from the console: `scene` takes `arg` as the scene name, other commands relay theirs.

    The answer is the engine state right after the command, with its `rev` (the one the engine answered with,
    else a forced read), so the screen never shows a stale scene.
    """
    from .regie import _setup_failure, _setup_kwargs, after_command, apply_scene

    body = await _json(request)
    setup = body.get("setup") is True  # sent from the setup view: acts on the rehearsal, never on the stream
    cmd = str(body.get("command") or "").strip().lower()
    arg = body.get("arg")
    tr = body.get("transition")
    if tr is not None:
        tr = str(tr).strip().lower()
        if tr not in transitions.TRANSITIONS:
            return JSONResponse({"error": _("unknown transition: {mode}", mode=tr)}, status_code=400)
    if cmd == "scene":
        out = await apply_scene(a.conn, a.mosque, arg, tr, setup=setup)
    elif cmd in live.COMMANDS:
        kwargs = ({"transition": tr} if tr else {}) | _setup_kwargs(setup)
        try:
            if live.choices(cmd):
                out = await run_in_threadpool(live.command, a.mosque, cmd, valeur=arg, **kwargs)
            else:
                out = await run_in_threadpool(live.command, a.mosque, cmd, arg=arg, **kwargs)
        except ValueError as e:
            return JSONResponse({"error": str(e)}, status_code=400)
        except live.OrchestratorError as e:
            return _setup_failure(e)
    else:
        return JSONResponse({"error": _("unknown command")}, status_code=400)
    if isinstance(out, JSONResponse):
        return out
    a.audit("studio.live.commande", commande=cmd, valeur=arg or "", setup=setup)
    if cmd == "scene" and isinstance(out.get("status"), dict):
        fresh = out["status"]  # apply_scene already holds the state after the command
    else:
        fresh = await run_in_threadpool(after_command, a.mosque, out, setup)  # may be blocking HTTP to the engine
    if cmd in ("stop", "cancel") and not live.on_air(fresh):
        recitation_live.clear(a.mosque["id"])
    return JSONResponse(fresh, headers={"Cache-Control": "no-store"})


def _etag(request: Request, etag: str) -> Response | None:
    """304 when the caller already holds this version (the body is then not sent again)."""
    if studio_assets.matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers={"ETag": etag})
    return None


def _not_found(scene: str) -> JSONResponse:
    return JSONResponse(
        {"error": _("unknown screen: {screen}", screen=scene)}, status_code=404, headers={"Cache-Control": "no-store"}
    )


@router.get("/studio/live/scene/{scene}.png")
async def live_scene_png(scene: str, request: Request, a: DeviceDep, setup: int = 0, scale: int = 1):
    """A scene as the engine draws it: the studio composes the picture itself (`compositing: "studio"`).

    Banner scenes come out transparent (laid over the camera), full screens opaque. `?setup=1`: the rehearsal's.
    """
    if not studio_assets.known_scene(scene):
        return _not_found(scene)
    made = await run_in_threadpool(studio_assets.scene_png, a.conn, a.mosque, scene, bool(setup))
    if made is None:
        return _not_found(scene)
    etag, png = made
    return _etag(request, etag) or Response(png, media_type="image/png", headers={"ETag": etag})


@router.get("/studio/live/logo.png")
async def live_logo_png(request: Request, a: DeviceDep, scale: int = 1):
    """The logo medallion of the overlay, exactly as `render_overlays` lays it (`?scale=2` for a sharper picture)."""
    etag, png = await run_in_threadpool(studio_assets.logo_png, a.mosque, scale)
    return _etag(request, etag) or Response(png, media_type="image/png", headers={"ETag": etag})


@router.get("/studio/live/screen/{screen}")
async def live_screen_doc(screen: str, request: Request, a: DeviceDep, setup: int = 0):
    """The mosque's template for one screen, as HTML the studio renders itself (it is a Chromium).

    `source: "gabarit"` carries the document (fonts inlined, nothing active), the values the engine would put in it
    and the intermission countdown's target; `source: "engine"` (no template for this screen) points at the PNG.
    """
    if not studio_assets.known_screen(screen):
        return _not_found(screen)
    made = await run_in_threadpool(studio_assets.screen_doc, a.conn, a.mosque, screen, bool(setup))
    if made is None:
        return _not_found(screen)
    etag, body = made
    return _etag(request, etag) or JSONResponse(body, headers={"ETag": etag, "Cache-Control": "no-store"})


@router.patch("/studio/live/overlays/{kind}")
async def live_overlay(kind: str, request: Request, a: DeviceDep):
    """Updates one overlay layer (qr, banner, logo, verse); the patch is merged onto the current state."""
    from .regie import apply_overlay

    return await apply_overlay(a, kind, await _json(request))


def _recitation_position(body: dict) -> tuple[dict | None, str | None]:
    """Strictly validate the studio's numeric position payload."""
    if set(body) != {"seq", "position"}:
        return None, "bad_position"
    seq = body.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        return None, "bad_seq"
    position = body["position"]
    if position is None:
        return None, None
    if not isinstance(position, dict) or set(position) != {"surah", "ayah", "word"}:
        return None, "bad_position"
    surah, ayah, word = position["surah"], position["ayah"], position["word"]
    if any(isinstance(value, bool) or not isinstance(value, int) for value in (surah, ayah, word)):
        return None, "bad_position"
    from ...surahs import SURAHS

    ayah_counts = {number: count for number, _ar, _latin, _en, _fr, count in SURAHS}
    if not (1 <= surah <= 114 and 1 <= ayah <= ayah_counts[surah] and 1 <= word <= 200):
        return None, "bad_position"
    return {"surah": surah, "ayah": ayah, "word": word}, None


@router.post("/studio/live/recitation")
async def live_recitation(request: Request, a: DeviceDep):
    """Accept the live Studio's numeric recitation position, never audio or transcript text."""
    body = await _json(request)
    position, error = _recitation_position(body)
    if error:
        return JSONResponse({"error": _("invalid recitation position"), "code": error}, status_code=422)

    wait = _recitation_limit.hit(f"d{a.device['id']}")
    if wait:
        return JSONResponse(
            {"error": _("too many requests"), "code": "rate_limited"},
            status_code=429,
            headers={"Retry-After": str(max(1, int(wait + 0.99)))},
        )

    setup = setup_session.current(a.conn, a.mosque["id"])
    if setup is not None:
        authorized = setup.get("device_id") == a.device["id"]
    else:
        holder = await run_in_threadpool(studio_publisher.current, a.conn, a.mosque)
        authorized = bool(holder and holder.get("source") == "device" and holder.get("device_id") == a.device["id"])
    if not authorized:
        return JSONResponse({"error": _("device is not publishing"), "code": "not_publishing"}, status_code=409)

    recitation_live.publish(a.mosque["id"], a.device["id"], body["seq"], position)
    return Response(status_code=204)


@router.post("/studio/live/captions")
async def live_captions(request: Request, a: DeviceDep):
    """What the publishing Studio heard of the khutba, and the French of what it was given to translate. Text only:
    kept in memory, then in the draft of the transcript beside the recording."""
    wait = _captions_limit.hit(f"d{a.device['id']}")
    if wait:
        return _too_many(wait)
    size = request.headers.get("content-length") or "0"
    if not size.isdecimal() or int(size) > captions_studio.MAX_BODY:
        return JSONResponse({"error": _("invalid captions"), "code": "bad_captions"}, status_code=422)
    body = captions_studio.parse(await request.body())
    if body is None:
        return JSONResponse({"error": _("invalid captions"), "code": "bad_captions"}, status_code=422)
    holder = await run_in_threadpool(studio_publisher.current, a.conn, a.mosque)
    if not (holder and holder.get("source") == "device" and holder.get("device_id") == a.device["id"]):
        return JSONResponse({"error": _("device is not publishing"), "code": "not_publishing"}, status_code=409)
    # the live only: never a rehearsal; and a mosque that chose the remote engine has it on the server
    if not captions_settings.on_studio(a.mosque) or setup_session.current(a.conn, a.mosque["id"]) is not None:
        return JSONResponse({"error": _("live captions are off"), "code": "off"}, status_code=409)
    machine = captions_settings.automatic(a.mosque)
    return await run_in_threadpool(captions_studio.report, a.mosque["id"], a.device["id"], body, machine=machine)


# ------------------------------------------------------------------ what the publishing device must know at once


def _publishing_device(request: Request) -> tuple[Actor, bool]:
    """(device, it feeds the live now). Opens and closes its own connection: the poll waits without one."""
    conn = db.connect(request.app.state.db_path)
    try:
        a = get_device_actor(request, conn)
        publishing = studio_publisher.device_publishing(conn, a.mosque, a.device["id"])
        if publishing is None:  # the relay is silent: whoever was publishing a moment ago still is
            publishing = studio_direct.last_device(a.mosque["id"]) == a.device["id"]
        return a, publishing
    finally:
        conn.close()


@router.get("/studio/live/events")
async def live_events(request: Request, rev: int | None = None, direct: int = 0, wait: float = 20.0):
    """Long poll: a new revision of the live state, the screens that ask for a direct picture, those that left."""
    a, publishing = await run_in_threadpool(_publishing_device, request)
    if not publishing:
        studio_direct.end(a.mosque["id"], a.device["id"])
        return JSONResponse({"error": _("device is not publishing"), "code": "not_publishing"}, status_code=409)
    hold = _events_limit.hit(f"d{a.device['id']}")
    if hold:
        return _too_many(hold)
    out = await studio_direct.events(a.mosque, a.device["id"], rev, direct == 1, wait, request.receive)
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


@router.post("/studio/live/direct/{session}")
async def live_direct_answer(session: str, request: Request, a: DeviceDep):
    """The Studio's answer to a screen's offer: its SDP, or a refusal (it already serves enough screens)."""
    hold = _answers_limit.hit(f"d{a.device['id']}")
    if hold:
        return _too_many(hold)
    body, sdp = sdp_of(await capped_body(request, 2 * studio_direct.MAX_SDP), studio_direct.MAX_SDP)
    if sdp is None and not body.get("refused"):
        return JSONResponse({"error": _("invalid body"), "code": "bad_answer"}, status_code=400)
    if not studio_direct.answer(a.mosque["id"], a.device["id"], session, None if body.get("refused") else sdp):
        return JSONResponse({"error": _("not found"), "code": "not_found"}, status_code=404)
    return Response(status_code=204)


def _face_durations(body: dict) -> tuple[float | None, float] | None:
    """The two durations of the studio's report, strictly validated; None when the body is anything else."""
    if set(body) != {"absence_s", "settled_s"}:
        return None

    def seconds(v) -> bool:
        return not isinstance(v, bool) and isinstance(v, int | float) and 0 <= v <= face_live.MAX_S

    absence, settled = body["absence_s"], body["settled_s"]
    if not seconds(settled) or not (absence is None or seconds(absence)):
        return None
    return absence, settled


@router.post("/studio/live/face")
async def live_face(request: Request, a: DeviceDep):
    """What the publishing Studio sees at the minbar: two durations, never a picture nor who it is."""
    seen = _face_durations(await _json(request))
    if seen is None:
        return JSONResponse({"error": _("invalid body"), "code": "bad_face"}, status_code=422)
    wait = _face_limit.hit(f"d{a.device['id']}")
    if wait:
        return _too_many(wait)
    # the live only: a rehearsal never moves the real programme
    holder = await run_in_threadpool(studio_publisher.current, a.conn, a.mosque)
    if not (holder and holder.get("source") == "device" and holder.get("device_id") == a.device["id"]):
        return JSONResponse({"error": _("device is not publishing"), "code": "not_publishing"}, status_code=409)
    face_live.publish(a.mosque["id"], a.device["id"], *seen)
    return Response(status_code=204)


# ------------------------------------------------------------------ setup mode (device)
# The device sees the programme as the orchestrator composes it, before any live: it takes a lease (renewed
# every few seconds), the orchestrator is woken if it sleeps, and the programme is read over WHEP through the
# back office. Nothing is sent to a destination in setup. The relay path always comes from the device's mosque.


@router.post("/studio/setup")
async def setup_enter(request: Request, a: DeviceDep):
    """`{"on": true}` takes or renews the setup lease and says where things stand; `{"on": false}` ends it."""
    body = await _json(request)
    on = body.get("on")
    if not isinstance(on, bool):
        return JSONResponse({"error": _("invalid body")}, status_code=400)
    if on:
        out = await run_in_threadpool(setup_session.enter, a.conn, a.mosque, a.device)
    else:
        out = await run_in_threadpool(setup_session.leave, a.conn, a.mosque, a.device)
        if out.get("held_by_other"):
            return JSONResponse(
                {"error": _("setup mode is held by another device"), "code": "setup_held"}, status_code=409
            )
        recitation_live.clear(a.mosque["id"])
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


@router.post("/studio/setup/whep")
async def setup_whep_offer(request: Request, a: DeviceDep):
    """Reads the programme of the device's mosque (WHEP), only while its setup lease holds."""
    if setup_session.current(a.conn, a.mosque["id"]) is None:
        return JSONResponse({"error": _("setup mode is not active"), "code": "setup_off"}, status_code=409)
    path = setup_session.program_path(a.conn, a.mosque)
    sdp = await request.body()
    if not sdp or len(sdp) > live_watch.MAX_SDP:
        return JSONResponse({"error": _("bad offer")}, status_code=400)
    try:
        status, answer, session = await live_watch.whep_offer(path, sdp)
    except live_watch.RelayUnavailable:
        return JSONResponse({"error": _("relay unavailable")}, status_code=503)
    if status != 201 or not session:
        # 404 from the relay: the orchestrator is not publishing the programme (yet)
        if status in (400, 404):
            return JSONResponse({"error": "offline"}, status_code=404)
        return JSONResponse({"error": "relay"}, status_code=502)
    return Response(
        answer,
        status_code=201,
        media_type="application/sdp",
        headers={"Location": f"/api/v1/studio/setup/whep/{session}", "Cache-Control": "no-store"},
    )


@router.delete("/studio/setup/whep/{session}")
async def setup_whep_close(session: str, a: DeviceDep):
    if not live_watch.WHEP_SESSION.match(session):
        raise NotFound()
    try:
        await live_watch.whep_close(setup_session.program_path(a.conn, a.mosque), session)
    except live_watch.RelayUnavailable:
        pass  # the relay is gone, and the session with it
    return Response(status_code=200)


# ------------------------------------------------------------------ console


def _manage(ctx: Ctx, write: bool = False) -> None:
    """The Devices page is for the people who drive the live: the `live` right, as administrator or manager."""
    if write:
        ctx.need_csrf()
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
        raise Forbidden()


def _device_of(ctx: Ctx, did: int) -> dict:
    dev = orm.first(ctx.conn, Device, id=did, mosque_id=ctx.mosque["id"])  # never another mosque's
    if dev is None:
        raise NotFound()
    return dev


def _holder_view(holder: dict | None) -> dict | None:
    if holder is None:
        return None
    return {k: holder[k] for k in ("source", "label", "since", "text", "device_id")}


@router.get("/studio/download")
async def studio_download(ctx: CtxDep):
    """The Sada Studio's installers (latest release), for the getting-started screen and the Devices page."""
    from .. import studio_download as dl

    return await run_in_threadpool(dl.latest)


@router.get("/studio/devices")
def devices(ctx: CtxDep):
    _manage(ctx)
    now = time.time()
    mid = ctx.mosque["id"]
    rows = orm.rows(
        ctx.conn, select(Device).where(Device.mosque_id == mid).order_by(Device.revoked_at.is_not(None), Device.id)
    )
    names = studio_devices.creator_names(ctx.conn, rows)
    order, slots = studio_plan.current_order(ctx.conn, ctx.mosque, now)
    me = ctx.user
    return {
        "devices": [studio_devices.public(d, now) | {"created_by_name": names.get(d["created_by"], "")} for d in rows],
        "incidents": [studio_incidents.public(i) for i in studio_incidents.open_incidents(ctx.conn, mid)],
        "publisher": _holder_view(studio_publisher.current(ctx.conn, ctx.mosque)),
        "order": order.as_dict(),
        "slots": [s.as_dict(now) for s in slots[:10]],
        "settings": studio_plan.settings(ctx.conn, mid),
        "can_takeover": ctx.can("admin"),
        "mail": {"configured": mailer.configured(), "email": me["email"], "subscribed": not me["studio_mail_optout"]},
        "pair_ttl": studio_devices.PAIR_TTL_S,
        "mosque": {"name": ctx.mosque["name"], "slug": ctx.mosque["slug"]},
    }


@router.post("/studio/devices/pair")
async def device_pair(ctx: CtxDep):
    body = await ctx.body()
    _manage(ctx, write=False)
    wait = _approve_limit.hit(f"u{ctx.user['id']}")
    if wait:
        return _too_many(wait)
    try:
        dev = studio_devices.approve(ctx.conn, ctx.mosque, ctx.user, body.get("user_code", ""), body.get("name", ""))
    except studio_devices.PairingError as e:
        db.audit(
            ctx.conn,
            ctx.mosque["id"],
            ctx.user["id"],
            "studio.appairage.refuse",
            "mosque",
            ctx.mosque["id"],
            ip=ctx.ip,
            motif=e.code,
        )
        return JSONResponse({"error": e.message, "code": e.code}, status_code=e.status)
    db.audit(
        ctx.conn,
        ctx.mosque["id"],
        ctx.user["id"],
        "studio.appareil.appaire",
        "appareil",
        dev["id"],
        ip=ctx.ip,
        nom=dev["name"],
    )
    return {
        "ok": True,
        "message": _("Device “{name}” paired. It connects within a few seconds.", name=dev["name"]),
        "device": dev,
    }


@router.patch("/studio/devices/{did}")
async def device_rename(did: int, ctx: CtxDep):
    body = await ctx.body()
    _manage(ctx)
    dev = _device_of(ctx, did)
    name = " ".join(str(body.get("name") or "").split())[:60]
    if not name:
        raise Invalid(_("Give the device a name (for example “Mosque PC”)."))
    if studio_devices.device_name_taken(ctx.conn, ctx.mosque["id"], name, except_id=did):
        raise Invalid(_("A device of this mosque already has this name."))
    ctx.conn.execute(Device.__table__.update().where(Device.id == did).values(name=name))
    orm.done(ctx.conn)
    db.audit(
        ctx.conn,
        ctx.mosque["id"],
        ctx.user["id"],
        "studio.appareil.renomme",
        "appareil",
        did,
        ip=ctx.ip,
        avant=dev["name"],
        apres=name,
    )
    return {"ok": True, "message": _("Device renamed."), "name": name}


@router.post("/studio/devices/{did}/revoke")
async def device_revoke(did: int, ctx: CtxDep):
    await ctx.body()
    _manage(ctx)
    dev = _device_of(ctx, did)
    if dev["revoked_at"]:
        return {"ok": True, "message": _("This device was already revoked.")}
    studio_devices.revoke(ctx.conn, dev, ctx.user["id"])
    cut = False
    claim = orm.first(ctx.conn, StudioClaim, mosque_id=ctx.mosque["id"])
    if claim and claim["device_id"] == did:
        cut = live_watch.kick(studio_publisher.path_of(ctx.mosque))  # its live in progress is cut, if the relay says so
        studio_publisher.release(ctx.conn, ctx.mosque["id"])
        recitation_live.clear(ctx.mosque["id"])
    ctx.conn.execute(
        StudioRun.__table__.update()
        .where(StudioRun.device_id == did, StudioRun.ended_at.is_(None), StudioRun.origin == "manual")
        .values(ended_at=time.time())
    )
    orm.done(ctx.conn)
    db.audit(
        ctx.conn,
        ctx.mosque["id"],
        ctx.user["id"],
        "studio.appareil.revoque",
        "appareil",
        did,
        ip=ctx.ip,
        nom=dev["name"],
        flux_coupe=cut,
    )
    return {
        "ok": True,
        "message": _("Device “{name}” revoked: it is refused from now on.", name=dev["name"]),
        "stream_cut": cut,
    }


@router.post("/studio/devices/{did}/rotate")
async def device_rotate(did: int, ctx: CtxDep):
    await ctx.body()
    _manage(ctx)
    dev = _device_of(ctx, did)
    if dev["revoked_at"]:
        raise Invalid(_("This device is revoked."))
    studio_devices.request_rotation(ctx.conn, did)
    db.audit(
        ctx.conn,
        ctx.mosque["id"],
        ctx.user["id"],
        "studio.appareil.rotation.demandee",
        "appareil",
        did,
        ip=ctx.ip,
        nom=dev["name"],
    )
    return {"ok": True, "message": _("New key requested: the device receives it at its next signal (within a minute).")}


@router.get("/studio/settings")
def settings_read(ctx: CtxDep):
    _manage(ctx)
    return studio_plan.settings(ctx.conn, ctx.mosque["id"])


@router.put("/studio/settings")
async def settings_write(ctx: CtxDep):
    body = await ctx.raw_body()
    ctx.require("admin")
    try:
        cfg = studio_plan.save_settings(ctx.conn, ctx.mosque["id"], body)
    except ValueError as e:
        raise Invalid(str(e)) from e
    db.audit(
        ctx.conn, ctx.mosque["id"], ctx.user["id"], "studio.reglages", "mosque", ctx.mosque["id"], ip=ctx.ip, **cfg
    )
    return {"ok": True, "message": _("Studio settings saved."), "settings": cfg}


@router.get("/studio/schedule")
def schedule(ctx: CtxDep):
    _manage(ctx)
    now = time.time()
    order, slots = studio_plan.current_order(ctx.conn, ctx.mosque, now)
    return {"order": order.as_dict(), "slots": [s.as_dict(now) for s in slots], "timezone": ctx.mosque["timezone"]}


@router.put("/studio/alerts/preferences")
async def alert_preferences(ctx: CtxDep):
    """The signed-in account's own address for the studio checks, and its (un)subscription."""
    body = await ctx.raw_body()
    _manage(ctx)
    values: dict = {}
    if "email" in body:
        email = str(body.get("email") or "").strip()
        if email and (len(email) > 200 or "@" not in email.strip("@") or any(c in email for c in " \r\n<>,;")):
            raise Invalid(_("This e-mail address is not valid."))
        values["email"] = email
    if "subscribed" in body:
        values["studio_mail_optout"] = 0 if body["subscribed"] in (True, "true", "1", 1) else 1
    if values:
        ctx.conn.execute(User.__table__.update().where(User.id == ctx.user["id"]).values(**values))
        orm.done(ctx.conn)
        db.audit(
            ctx.conn,
            ctx.mosque["id"],
            ctx.user["id"],
            "studio.alertes.preferences",
            "compte",
            ctx.user["id"],
            ip=ctx.ip,
            abonne=values.get("studio_mail_optout") == 0 if "studio_mail_optout" in values else None,
        )
    return {"ok": True, "message": _("Alert preferences saved.")}


# ------------------------------------------------------------------ unsubscribe link of the mails (public)


@router.api_route("/studio/unsubscribe", methods=["GET", "POST"])
def unsubscribe(conn: ConnDep, u: int = 0, t: str = ""):
    import hmac

    user = orm.first(conn, User, id=u) if u else None
    if not user or not hmac.compare_digest(t or "-", studio_incidents.unsubscribe_token(u)):
        return HTMLResponse("<p>Lien invalide.</p>", status_code=400)
    conn.execute(User.__table__.update().where(User.id == u).values(studio_mail_optout=1))
    orm.done(conn)
    db.audit(conn, user["mosque_id"], u, "studio.alertes.desabonnement", "compte", u)
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8><title>Sada</title>"
        "<p>C'est fait : vous ne recevrez plus les messages de contrôle du studio. "
        "Vous pouvez vous réabonner depuis la page « Appareils » de la console.</p>"
    )


@router.get("/studio/incidents")
def incidents(ctx: CtxDep):
    _manage(ctx)
    return [studio_incidents.public(i) for i in studio_incidents.open_incidents(ctx.conn, ctx.mosque["id"])]
