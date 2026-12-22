"""Machine-to-machine endpoints: no session, a token in `X-Internal-Token`.

Only orchestrators call them: each with its mosque's agent token, or with the shared local token
while the instance has a single mosque. They never go through the browser: the
CSP, the CSRF and the permissions of the JSON API do not apply here.
"""

from __future__ import annotations

from urllib.parse import urlparse

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

from ...i18n import _
from .. import (
    branding,
    captions_live,
    captions_remote,
    captions_settings,
    captions_studio,
    db,
    destinations,
    events_store,
    gabarit,
    internal,
    live_input,
    live_watch,
    orm,
    prayer_times,
    setup_session,
    storage,
    stream_quality,
    studio_preview,
    studio_publisher,
    studio_service,
    tarawih,
)
from .. import screens as screens_mod
from .. import variables_ecran as variables_mod
from ..context import ConnDep
from ..models import Mosque, Notification
from ..studio_publisher import Who

router = APIRouter()


def _refuse() -> JSONResponse:
    return JSONResponse({"error": _("internal token required")}, status_code=403)


def _mosque_id(conn, port: int) -> int | None:
    """The mosque whose orchestrator listens on `port`, or the only mosque."""
    mosques = orm.rows(conn, select(Mosque.id, Mosque.orchestrator_url))
    ids = [m["id"] for m in mosques if port and urlparse(m["orchestrator_url"] or "").port == port]
    if not ids and len(mosques) == 1:
        ids = [mosques[0]["id"]]
    return ids[0] if len(ids) == 1 else None


def _caller(request: Request, conn, port: int) -> int | JSONResponse:
    """Mosque of the calling orchestrator.

    A mosque's own agent token names it: the port is then ignored, and that token opens nothing
    of another mosque. The shared local token (one machine, both processes) only holds while the
    instance has a single mosque: with several, it would let any orchestrator read every mosque.
    """
    given = request.headers.get(internal.HEADER)
    if not given:
        return _refuse()
    mid = internal.agent_mosque(conn, given)
    if mid is not None:
        return mid
    if not internal.check(given):
        return _refuse()
    if conn.scalar(select(func.count()).select_from(Mosque)) > 1:
        return JSONResponse({"error": _("several mosques: a per-mosque agent token is required")}, status_code=403)
    mid = _mosque_id(conn, port)
    if mid is None:
        return JSONResponse({"error": _("cannot determine the mosque")}, status_code=404)
    return mid


@router.get("/internal/notification-settings")
def notification_settings(request: Request, conn: ConnDep, port: int = 0):
    """Notification settings of the mosque whose orchestrator listens on `port` (or of the only mosque)."""
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    r = orm.first(conn, Notification, mosque_id=mid) or {}
    return {
        "mosque_id": mid,
        "mode": r.get("mode", ""),
        "webhook": r.get("webhook", ""),
        "telegram_token": r.get("telegram_token", ""),
        "telegram_chat": r.get("telegram_chat", ""),
    }


@router.get("/internal/live-targets")
def live_targets(request: Request, conn: ConnDep, port: int = 0):
    """Enabled live destinations, keys in clear: the encoder needs the whole address."""
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    return {"mosque_id": mid, "urls": destinations.effective(conn, mid)}


@router.get("/internal/stream-quality")
def stream_quality_target(request: Request, conn: ConnDep, port: int = 0):
    """Resolution, frame rate and video bit rate the encoder of this mosque must use."""
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    return {"mosque_id": mid, **stream_quality.effective(conn, mid)}


@router.get("/internal/storage")
def storage_target(request: Request, conn: ConnDep, port: int = 0):
    """Bucket, keys and folder the engine needs to send the replays; null when nothing is configured."""
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    return {"mosque_id": mid, "target": storage.effective(conn, mid)}


@router.get("/internal/screens")
def screen_texts(request: Request, conn: ConnDep, port: int = 0):
    """Texts the mosque changed on the live screens: {écran: {champ: texte}}; empty = defaults."""
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    mosque = orm.first(conn, Mosque, id=mid)
    if not mosque:
        return JSONResponse({"error": _("mosque not found")}, status_code=404)
    return {
        "mosque_id": mid,
        "screens": screens_mod.saved(conn, mid),
        "variables": variables_mod.variables(conn, mosque),
    }


@router.get("/internal/events")
def mosque_events(request: Request, conn: ConnDep, port: int = 0):
    """Programme of the calling orchestrator's mosque (dars, conferences), as raw entries."""
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    nightly = tarawih.events(conn, mid)  # built from the Tarawih settings, never kept in the programme
    return {"mosque_id": mid, "events": events_store.read(conn, mid) + nightly}


@router.get("/internal/times")
def mosque_times(request: Request, conn: ConnDep, port: int = 0):
    """Today's prayer times of the calling orchestrator's mosque, from whichever source the mosque chose."""
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    mosque = orm.first(conn, Mosque, id=mid)
    try:
        return {"mosque_id": mid, "times": prayer_times.times(conn, mosque)}
    except Exception as e:  # noqa: BLE001 — no source at all: the orchestrator falls back locally
        return JSONResponse({"error": str(e)}, status_code=503)


@router.post("/internal/publish-auth")
async def publish_auth(request: Request, conn: ConnDep):
    """Asked by the stream receiver (MediaMTX `authHTTPAddress`) for every publish or read.

    Publishing `live/<slug>` needs the mosque's stream key as password, or (WebRTC/WHIP only) a
    studio token issued for that mosque (`studio_token`). Reading is only for the
    orchestrators and the back office (control room monitors, proxied behind the session), inside
    the private network: the receiver's read ports are never published.
    """
    import ipaddress

    try:
        q = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse({}, status_code=400)
    action, path = q.get("action"), str(q.get("path") or "")
    slug = path.removeprefix("live/") if path.startswith("live/") else ""
    if action == "publish" and slug.endswith("-prog"):
        # programme copy sent by an orchestrator (monitoring), private network only
        try:
            ok = ipaddress.ip_address(str(q.get("ip") or "")).is_private
        except ValueError:
            ok = False
    elif action == "publish" and studio_preview.slug_of_path(slug) and orm.first(conn, Mosque, slug=slug) is None:
        # the Sada Studio's picture asked by the control room: a preview token over WHIP, nothing else; it is
        # not the live's publisher (no claim taken), and no orchestrator reads this path
        base = studio_preview.slug_of_path(slug) or ""
        ok = q.get("protocol") == "webrtc" and internal.preview_publisher(conn, base, q.get("token")) is not None
    elif action == "publish":
        who = None
        if internal.publish_allowed(conn, slug, q.get("password")):
            who = Who("obs", label=_("OBS"))
        elif q.get("protocol") == "webrtc" and q.get("token"):
            # studio session (WHIP): short-lived token issued to a signed-in user or a paired device
            who = internal.studio_publisher(conn, slug, q.get("token"))
        ok = who is not None
        if ok:
            # one publisher per mosque: a second one is refused with its reason, the holder is remembered
            mosque = orm.first(conn, Mosque, slug=slug)
            if mosque:
                allowed, holder = studio_publisher.admit(conn, mosque, who)
                if not allowed:
                    db.audit(
                        conn, mosque["id"], who.user_id, "studio.publication.refusee", "mosque", mosque["id"],
                        ip=q.get("ip"), demandeur=who.source, appareil=who.device_id, detenteur=holder["source"],
                    )  # fmt: skip
                    return JSONResponse(studio_publisher.refusal(holder), status_code=401)
                studio_publisher.record(conn, mosque, who)
    elif action == "api":
        # stream health for the control room: the back office only, with its derived credentials
        try:
            ok = ipaddress.ip_address(str(q.get("ip") or "")).is_private
        except ValueError:
            ok = False
        ok = ok and live_watch.api_allowed(q.get("user"), q.get("password"))
    elif action in ("read", "playback"):
        try:
            ok = bool(slug) and ipaddress.ip_address(str(q.get("ip") or "")).is_private
        except ValueError:
            ok = False
    else:
        ok = False
    return JSONResponse({}, status_code=200 if ok else 401)


@router.get("/internal/gabarit")
def gabarit_page(request: Request, conn: ConnDep, port: int = 0):
    """Le fichier d'écrans importé par la mosquée, tel qu'il doit s'afficher à l'antenne.

    La page est servie décorée (l'écran voulu est rendu visible) et les textes de la mosquée y sont
    posés, exactement comme pour l'aperçu : c'est le même document, donc la même image.
    ``variables`` porte ce que le moteur seul connaît (logo, nom, textes arabes saisis).
    """
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    mosquee = orm.first(conn, Mosque, id=mid) or {}
    fichier = gabarit.lire(mosquee)
    if not fichier:
        return {"mosque_id": mid, "nom": "", "present": False, "pages": {}, "variables": {}}
    valeurs = variables_mod.variables(conn, mosquee)
    # The engine renders the page from a local file: a server-relative logo address would not load.
    # The logo is therefore embedded in the page itself.
    if valeurs.get("logo"):
        valeurs["logo"] = branding.data_url(mosquee)
    # une page par écran (plein ou bandeau), chacune avec l'écran voulu visible : le moteur n'a pas
    # à découper le HTML. Un écran absent du fichier donne une page vide, et le moteur dessine alors.
    pages = {e: gabarit.pour_ecran(fichier, e) for e in gabarit.CONNUS}
    return {"mosque_id": mid, "nom": mosquee.get("name") or "", "present": True, "pages": pages, "variables": valeurs}


@router.get("/internal/setup-leases")
def setup_leases(request: Request, conn: ConnDep):
    """The mosques whose orchestrator is wanted awake for a studio device in setup mode (platform scaler).

    Shared local token only: it lists every mosque, so no mosque's own agent token opens it."""
    if not internal.check(request.headers.get(internal.HEADER)):
        return _refuse()
    return {"leases": setup_session.leases(conn)}


@router.get("/internal/live-input")
def live_input_url(request: Request, conn: ConnDep, port: int = 0):
    """Address the encoder must read; empty when nothing was configured in the interface."""
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    return {"mosque_id": mid, "url": live_input.effective(conn, mid)}


@router.get("/internal/captions")
def captions_wanted(
    request: Request, conn: ConnDep, port: int = 0, air: int = 0, muted: int = 0, warm: int = 0, after: int = 0
):
    """Whether this mosque wants its khutba captioned, and by whom: asked now and then by its orchestrator, which
    says at the same time whether a khutba is on air, and which sentences of the Studio it already has."""
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    mosque = orm.first(conn, Mosque, id=mid) or {}
    wanted = captions_settings.wanted(mosque)
    captions_live.air(mid, bool(air), bool(muted))
    if not wanted["enabled"] or wanted["engine"] != "local":
        captions_studio.clear(mid)
        return {"mosque_id": mid, **wanted}
    studio = captions_studio.for_engine(mid, bool(air), bool(muted), bool(warm), after)
    return {"mosque_id": mid, **wanted, "studio": studio}


@router.post("/internal/captions")
async def captions_publish(request: Request, conn: ConnDep, port: int = 0):
    """Captions just produced for the live, and what the engine is doing. Kept in memory only."""
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    batch = captions_settings.batch(await request.body())
    if batch is None:
        return JSONResponse({"error": _("invalid captions")}, status_code=422)
    run, n, state, segments = batch
    mosque = orm.first(conn, Mosque, id=mid) or {}
    if not mosque.get("captions_screens") or setup_session.current(conn, mid) is not None:
        captions_live.clear(mid)
        return JSONResponse({"error": _("live captions are off")}, status_code=409)
    if captions_studio.yields(mid):
        captions_live.publish(mid, run, n, segments, state)
    return {"ok": True}


@router.post("/internal/captions/session")
def captions_session(request: Request, conn: ConnDep, port: int = 0):
    """Opens a session at the remote provider for the khutba on air: a one-time address, never the key.

    Everything is checked again here: the mosque chose the remote provider, and this is no rehearsal."""
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    mosque = orm.first(conn, Mosque, id=mid) or {}
    wanted = captions_settings.wanted(mosque)
    if not wanted["enabled"] or wanted["engine"] != "gladia" or setup_session.current(conn, mid) is not None:
        return JSONResponse({"error": _("live captions are off"), "code": "off"}, status_code=409)
    try:
        return captions_remote.open_session(conn, mid, wanted["translate"])
    except captions_remote.Refused as e:
        return JSONResponse({"error": _("remote transcription unavailable"), "code": e.code}, status_code=503)


@router.post("/internal/captions/session/end")
def captions_session_end(request: Request, conn: ConnDep, port: int = 0):
    """The remote sessions of the calling mosque are over; the provider is asked to delete them."""
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    captions_remote.close_all(conn, mid)
    return {"ok": True}


@router.post("/internal/studio-live/end")
async def studio_live_end(request: Request, conn: ConnDep, port: int = 0):
    """The orchestrator ended the live after a signal loss: closes the studio's manual live and stops the running slot
    (journaled with the reason `signal_perdu`). Idempotent; body `{"lost_at": epoch s}` bounds what is closed."""
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    try:
        body = await request.json()
        lost_at = float(body["lost_at"]) if isinstance(body, dict) and body.get("lost_at") is not None else None
        reason = str(body.get("reason") or "") if isinstance(body, dict) else ""
    except Exception:  # noqa: BLE001
        lost_at, reason = None, ""
    mosque = orm.first(conn, Mosque, id=mid)
    return {"mosque_id": mid, **studio_service.end_lost(conn, mosque, lost_at, reason=reason)}


@router.get("/internal/studio-live")
def studio_live(request: Request, conn: ConnDep, port: int = 0):
    """Type and title announced for the live in progress (studio device or schedule), for the replay:
    the orchestrator of the mosque reads them to name the recording."""
    mid = _caller(request, conn, port)
    if isinstance(mid, JSONResponse):
        return mid
    mosque = orm.first(conn, Mosque, id=mid)
    out = {"mosque_id": mid, **studio_service.current_announcement(conn, mosque)}
    # who feeds the relay path: a Sada Studio device composes its own picture, the orchestrator then only relays
    # it. Absent when the relay does not answer, so the orchestrator keeps what it had.
    known, source = studio_publisher.editor(conn, mosque)
    if known:
        out["publisher"] = source
    # the verse the publishing Studio is reciting, so the engine can draw it: numbers only, never text
    from ..recitation_live import current as recitation

    live_position = recitation(mid)
    if live_position and live_position.get("position"):
        out["recitation"] = live_position["position"]
    return out
