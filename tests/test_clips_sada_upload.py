"""Tests connexion instance Sadā + téléversement par morceaux dans clips_app."""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from sada.clips_app import db, sada_client
from sada.clips_app.app import app
from sada.clips_app.models import Job


def _make_mock_transport(received: dict) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/login-challenge":
            return httpx.Response(200, json={"pre": "tok-pre"})
        if path == "/api/v1/login":
            return httpx.Response(
                200,
                json={
                    "csrf": "csrf-123",
                    "user": {"id": 1, "username": "admin"},
                    "mosque": None,
                    "mosques": [{"id": 7, "name": "Mosquée Test", "slug": "test"}],
                },
                headers={"set-cookie": "session=abc; Path=/"},
            )
        if path == "/api/v1/mosques/select":
            assert request.headers.get("x-csrf") == "csrf-123"
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "csrf": "csrf-123",
                    "user": {"id": 1, "username": "admin"},
                    "mosque": {"id": body["mosque_id"], "name": "Mosquée Test", "slug": "test"},
                    "mosques": [{"id": 7, "name": "Mosquée Test", "slug": "test"}],
                },
            )
        if path == "/api/v1/imports/video/uploads" and request.method == "POST":
            assert request.headers.get("x-csrf") == "csrf-123"
            received["open"] = json.loads(request.content)
            received["chunks"] = []
            return httpx.Response(200, json={"id": "up-42", "chunk": 4})
        if path == "/api/v1/imports/video/uploads/up-42" and request.method == "PUT":
            assert request.headers.get("x-csrf") == "csrf-123"
            received["chunks"].append((int(request.url.params["offset"]), request.content))
            return httpx.Response(200, json={"ok": True})
        if path == "/api/v1/imports/video/uploads/up-42/complete" and request.method == "POST":
            assert request.headers.get("x-csrf") == "csrf-123"
            received["completed"] = True
            return httpx.Response(200, json={"run": "run-99", "message": "ok"})
        if path == "/api/v1/logout":
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={"error": f"not found: {path}"})

    return httpx.MockTransport(handler)


def test_sada_connect_and_chunked_upload(tmp_path: Path):
    db.init_db(f"sqlite:///{tmp_path / 'clips.db'}")

    received: dict = {}
    session_file = tmp_path / "sada_session.json"
    sada_client.set_session_path(session_file)
    sada_client.disconnect()
    sada_client.set_transport(_make_mock_transport(received))

    try:
        client = TestClient(app)

        # 1. Non connecté -> upload refusé
        r0 = client.post("/api/sada/upload", json={"job_id": 1})
        assert r0.status_code == 401

        # 2. Connexion (sélection auto de l'unique mosquée)
        r_conn = client.post(
            "/api/sada/connect",
            json={"url": "https://sada.example.test", "username": "admin", "password": "secret"},
        )
        assert r_conn.status_code == 200, r_conn.text
        st = r_conn.json()
        assert st["connected"] is True
        assert st["mosque"]["id"] == 7
        assert session_file.is_file()

        # 2b. Simuler un redémarrage : cache mémoire vidé, session rechargée du disque
        sada_client._conn = None
        st_reloaded = client.get("/api/sada/status").json()
        assert st_reloaded["connected"] is True
        assert st_reloaded["mosque"]["id"] == 7

        # 3. Créer un faux job terminé avec un fichier de 10 octets
        mp4 = tmp_path / "sermon.mp4"
        mp4.write_bytes(b"0123456789")
        s = db.open_session()
        src_job = Job(kind="habillage", target_id=1, status="done", progress=1.0, output_path=str(mp4))
        s.add(src_job)
        s.commit()
        s.refresh(src_job)
        src_job_id = src_job.id
        s.close()

        # 4. Lancer le téléversement
        r_up = client.post(
            "/api/sada/upload",
            json={"job_id": src_job_id, "kind": "khutbah", "title": "Sermon du vendredi", "speaker": "Imam"},
        )
        assert r_up.status_code == 202, r_up.text
        up_job_id = r_up.json()["id"]

        # 5. Attendre la fin du job
        final = None
        for _ in range(50):
            rj = client.get(f"/api/jobs/{up_job_id}")
            final = rj.json()
            if final["status"] in ("done", "failed"):
                break
            time.sleep(0.05)

        assert final is not None
        assert final["status"] == "done", final
        assert final["output_path"] == "sada:run-99"
        assert received["open"]["size"] == "10"
        assert received["open"]["kind"] == "khutbah"
        assert received["open"]["title"] == "Sermon du vendredi"
        assert received["chunks"] == [(0, b"0123"), (4, b"4567"), (8, b"89")]
        assert received["completed"] is True

        # 6. Déconnexion
        r_disc = client.post("/api/sada/disconnect")
        assert r_disc.status_code == 200
        assert r_disc.json()["connected"] is False
        assert not session_file.exists()
    finally:
        sada_client.disconnect()
        sada_client.set_transport(None)
        sada_client.set_session_path(None)
