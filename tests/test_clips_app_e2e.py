import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sada.clips_app.app import app
from sada.clips_app.db import init_db


def test_mosque_video_habillage_clip_crud(tmp_path):
    init_db(f"sqlite:///{tmp_path / 'test.db'}")
    client = TestClient(app)

    m = client.post("/api/mosques", json={"name": "Mosquée Test", "primary_color": "#1B4332"})
    assert m.status_code == 201
    mid = m.json()["id"]

    v = client.post(
        "/api/videos", json={"mosque_id": mid, "title": "Khutba du vendredi", "source_path": "/tmp/none.mp4"}
    )
    assert v.status_code == 201
    vid = v.json()["id"]

    h = client.put(f"/api/videos/{vid}/habillage", json={"options": {"title": "La patience", "speaker": "Imam Test"}})
    assert h.status_code == 200
    assert h.json()["options"]["title"] == "La patience"

    c = client.post("/api/clips", json={"video_id": vid, "title": "Extrait 1", "start_s": 10.0, "end_s": 45.0})
    assert c.status_code == 201
    cid = c.json()["id"]

    p = client.patch(f"/api/clips/{cid}", json={"decision": "kept"})
    assert p.status_code == 200
    assert p.json()["decision"] == "kept"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg absent")
def test_habillage_apercu_real_ffmpeg(tmp_path, monkeypatch):
    from sada.clips_app import config

    monkeypatch.setattr(config, "settings", config.Settings(data_dir=tmp_path))
    init_db(f"sqlite:///{tmp_path / 'test2.db'}")
    src = tmp_path / "sample.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=640x360:d=2",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=stereo",
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(src),
        ],
        check=True,
        capture_output=True,
    )
    client = TestClient(app)
    mid = client.post("/api/mosques", json={"name": "Mosquée Al-Nour"}).json()["id"]
    v = client.post("/api/videos", json={"mosque_id": mid, "title": "Test", "source_path": str(src)})
    assert v.status_code == 201
    assert v.json()["duration_s"] == pytest.approx(2.0, abs=0.3)
    vid = v.json()["id"]

    r = client.post(f"/api/videos/{vid}/habillage/apercu")
    assert r.status_code == 200
    preview = Path(r.json()["preview_path"])
    assert preview.is_file() and preview.stat().st_size > 1000


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg absent")
def test_upload_and_async_render_jobs(tmp_path, monkeypatch):
    import time

    from sada.clips_app import config

    monkeypatch.setattr(config, "settings", config.Settings(data_dir=tmp_path))
    init_db(f"sqlite:///{tmp_path / 'test_jobs.db'}")
    src = tmp_path / "source.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=darkgreen:s=640x360:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100:duration=2",
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(src),
        ],
        check=True,
        capture_output=True,
    )
    client = TestClient(app)
    mid = client.post("/api/mosques", json={"name": "Mosquée Sadā", "primary_color": "#1B4332"}).json()["id"]

    with src.open("rb") as f:
        up = client.post(
            "/api/videos/upload",
            data={"mosque_id": str(mid), "title": "Rappel du vendredi", "speaker": "Imam Ali"},
            files={"file": ("rappel.mp4", f, "video/mp4")},
        )
    assert up.status_code == 201
    vid = up.json()["id"]
    assert up.json()["duration_s"] == pytest.approx(2.0, abs=0.3)

    # Async habillage render
    j1 = client.post(f"/api/videos/{vid}/habillage/rendu")
    assert j1.status_code == 202
    j1_id = j1.json()["id"]

    # Async clip render
    c = client.post("/api/clips", json={"video_id": vid, "title": "Court extrait", "start_s": 0.2, "end_s": 1.5})
    assert c.status_code == 201
    cid = c.json()["id"]
    j2 = client.post(f"/api/clips/{cid}/rendu")
    assert j2.status_code == 202
    j2_id = j2.json()["id"]

    deadline = time.time() + 45
    s1 = s2 = None
    while time.time() < deadline:
        s1 = client.get(f"/api/jobs/{j1_id}").json()
        s2 = client.get(f"/api/jobs/{j2_id}").json()
        if s1["status"] in ("done", "failed") and s2["status"] in ("done", "failed"):
            break
        time.sleep(0.25)

    assert s1["status"] == "done", s1
    assert Path(s1["output_path"]).is_file()
    assert s2["status"] == "done", s2
    assert Path(s2["output_path"]).is_file()
    dl = client.get(f"/api/jobs/{j2_id}/download")
    assert dl.status_code == 200 and len(dl.content) > 1000
