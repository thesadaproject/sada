"""Client HTTP vers une instance Sadā (connexion session + téléversement par morceaux)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock

import httpx


class SadaError(RuntimeError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class SadaConnection:
    base_url: str
    csrf: str
    cookies: dict[str, str]
    user: dict | None = None
    mosque: dict | None = None
    mosques: list[dict] = field(default_factory=list)


_lock = Lock()
_conn: SadaConnection | None = None
_transport: httpx.BaseTransport | None = None


def set_transport(transport: httpx.BaseTransport | None) -> None:
    """Permet d'injecter un transport httpx (ex. tests sans réseau)."""
    global _transport
    _transport = transport


def _normalize_url(url: str) -> str:
    u = (url or "").strip().rstrip("/")
    if not u:
        raise SadaError("URL de l'instance Sadā requise.")
    if not (u.startswith("http://") or u.startswith("https://")):
        u = "https://" + u
    return u


def _make_client(base_url: str, cookies: dict[str, str] | None = None) -> httpx.Client:
    kwargs: dict = {
        "base_url": base_url,
        "timeout": httpx.Timeout(60.0, connect=15.0),
        "follow_redirects": True,
    }
    if cookies:
        kwargs["cookies"] = cookies
    if _transport is not None:
        kwargs["transport"] = _transport
    return httpx.Client(**kwargs)


def get_status() -> dict:
    with _lock:
        c = _conn
    if not c:
        return {"connected": False, "url": None, "user": None, "mosque": None, "mosques": []}
    return {
        "connected": True,
        "url": c.base_url,
        "user": c.user,
        "mosque": c.mosque,
        "mosques": c.mosques,
    }


def connect(url: str, username: str, password: str, mosque_id: int | None = None) -> dict:
    base_url = _normalize_url(url)
    if not username.strip() or not password:
        raise SadaError("Identifiant et mot de passe requis.")
    try:
        with _make_client(base_url) as client:
            r_ch = client.get("/api/v1/login-challenge")
            if r_ch.status_code != 200:
                raise SadaError(f"Impossible de joindre l'instance ({r_ch.status_code}).", 502)
            pre = (r_ch.json() or {}).get("pre")
            if not pre:
                raise SadaError("Réponse inattendue de l'instance (challenge absent).", 502)

            r_login = client.post(
                "/api/v1/login",
                data={"username": username.strip(), "password": password, "pre": pre},
            )
            if r_login.status_code == 401:
                raise SadaError("Identifiants incorrects.", 401)
            if r_login.status_code == 429:
                raise SadaError("Trop de tentatives, réessayez plus tard.", 429)
            if r_login.status_code >= 400:
                raise SadaError(f"Échec de connexion ({r_login.status_code}).", r_login.status_code)

            state = r_login.json() or {}
            csrf = state.get("csrf") or ""
            mosque = state.get("mosque")
            mosques = state.get("mosques") or []

            target_mid = mosque_id
            if target_mid is None and not mosque and len(mosques) == 1:
                target_mid = mosques[0].get("id")

            if target_mid is not None:
                r_sel = client.post(
                    "/api/v1/mosques/select",
                    json={"mosque_id": target_mid},
                    headers={"X-CSRF": csrf} if csrf else {},
                )
                if r_sel.status_code >= 400:
                    raise SadaError(f"Impossible de sélectionner la mosquée ({r_sel.status_code}).", r_sel.status_code)
                state = r_sel.json() or state
                csrf = state.get("csrf") or csrf
                mosque = state.get("mosque")
                mosques = state.get("mosques") or mosques

            cookies = dict(client.cookies)
            conn = SadaConnection(
                base_url=base_url,
                csrf=csrf,
                cookies=cookies,
                user=state.get("user"),
                mosque=mosque,
                mosques=mosques,
            )
    except SadaError:
        raise
    except httpx.HTTPError as e:
        raise SadaError(f"Erreur réseau vers l'instance Sadā : {e}", 502) from e

    with _lock:
        global _conn
        _conn = conn
    return get_status()


def select_mosque(mosque_id: int) -> dict:
    global _conn
    with _lock:
        c = _conn
    if not c:
        raise SadaError("Non connecté à une instance Sadā.", 401)
    try:
        with _make_client(c.base_url, c.cookies) as client:
            r = client.post(
                "/api/v1/mosques/select",
                json={"mosque_id": mosque_id},
                headers={"X-CSRF": c.csrf} if c.csrf else {},
            )
            if r.status_code >= 400:
                raise SadaError(f"Impossible de sélectionner la mosquée ({r.status_code}).", r.status_code)
            state = r.json() or {}
            new_conn = SadaConnection(
                base_url=c.base_url,
                csrf=state.get("csrf") or c.csrf,
                cookies=dict(client.cookies),
                user=state.get("user") or c.user,
                mosque=state.get("mosque"),
                mosques=state.get("mosques") or c.mosques,
            )
    except SadaError:
        raise
    except httpx.HTTPError as e:
        raise SadaError(f"Erreur réseau vers l'instance Sadā : {e}", 502) from e

    with _lock:
        _conn = new_conn
    return get_status()


def disconnect() -> dict:
    with _lock:
        global _conn
        c = _conn
        _conn = None
    if c:
        try:
            with _make_client(c.base_url, c.cookies) as client:
                client.post("/api/v1/logout", headers={"X-CSRF": c.csrf} if c.csrf else {})
        except Exception:
            pass
    return get_status()


def require_connection() -> SadaConnection:
    with _lock:
        c = _conn
    if not c:
        raise SadaError("Non connecté à une instance Sadā.", 401)
    if not c.mosque:
        raise SadaError("Aucune mosquée sélectionnée sur l'instance Sadā.", 400)
    return c


def upload_file(
    file_path: Path,
    meta: dict,
    on_progress: Callable[[float], None] | None = None,
) -> dict:
    """Téléverse un fichier vidéo vers l'instance Sadā connectée par morceaux."""
    c = require_connection()
    if not file_path.is_file():
        raise SadaError(f"Fichier introuvable : {file_path}", 404)
    total_size = file_path.stat().st_size
    if total_size <= 0:
        raise SadaError("Fichier vidéo vide.", 400)

    headers = {"X-CSRF": c.csrf} if c.csrf else {}
    payload = {
        "size": str(total_size),
        "filename": meta.get("filename") or file_path.name,
        "kind": meta.get("kind") or "dars",
        "title": meta.get("title") or file_path.stem,
        "speaker": meta.get("speaker") or "",
        "date": meta.get("date") or "",
    }

    try:
        with _make_client(c.base_url, c.cookies) as client:
            r_open = client.post("/api/v1/imports/video/uploads", json=payload, headers=headers)
            if r_open.status_code >= 400:
                msg = _extract_error(r_open, "Impossible d'ouvrir le téléversement")
                raise SadaError(msg, r_open.status_code)
            opened = r_open.json() or {}
            uid = opened.get("id")
            chunk_size = int(opened.get("chunk") or (8 * 1024 * 1024))
            if not uid:
                raise SadaError("Réponse inattendue à l'ouverture du téléversement.", 502)

            offset = 0
            with file_path.open("rb") as f:
                while offset < total_size:
                    chunk = f.read(chunk_size)
                    if not chunk:
                        break
                    r_put = client.put(
                        f"/api/v1/imports/video/uploads/{uid}",
                        params={"offset": offset},
                        content=chunk,
                        headers={**headers, "Content-Type": "application/octet-stream"},
                    )
                    if r_put.status_code >= 400:
                        msg = _extract_error(r_put, "Erreur lors de l'envoi d'un morceau")
                        raise SadaError(msg, r_put.status_code)
                    offset += len(chunk)
                    if on_progress:
                        on_progress(min(0.95, offset / total_size))

            r_done = client.post(f"/api/v1/imports/video/uploads/{uid}/complete", headers=headers)
            if r_done.status_code >= 400:
                msg = _extract_error(r_done, "Erreur à la finalisation du téléversement")
                raise SadaError(msg, r_done.status_code)
            result = r_done.json() or {}
            if on_progress:
                on_progress(1.0)
            return {
                "run": result.get("run"),
                "message": result.get("message") or "Vidéo téléversée sur Sadā.",
            }
    except SadaError:
        raise
    except httpx.HTTPError as e:
        raise SadaError(f"Erreur réseau pendant le téléversement : {e}", 502) from e


def _extract_error(resp: httpx.Response, fallback: str) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            return str(data.get("message") or data.get("detail") or data.get("error") or fallback)
    except Exception:
        pass
    return f"{fallback} ({resp.status_code})"
