"""One clip engine: the offline clipping app and the server run the same code.

The engine is `sada.pipeline`. The clipping app (`sada.clips_app`) keeps only its own catalogue and calls the
engine; it must not carry a copy of the engine's lookups (ffmpeg, the mosque's colours, fonts).
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import sada.pipeline
from sada.clips_app import config, jobs
from sada.clips_app.app import app
from sada.clips_app.db import init_db, open_session
from sada.clips_app.models import Job
from sada.pipeline import binaries
from sada.pipeline import clips as clip_engine
from sada.pipeline import habillage as hab_engine

PIPELINE = Path(sada.pipeline.__file__).parent
CLIPS_APP = Path(jobs.__file__).parent


# ---------------------------------------------------------------- where ffmpeg is


@pytest.fixture
def no_machine_ffmpeg(monkeypatch):
    """A machine with no ffmpeg anywhere: no variable, nothing on the PATH, no shipped copy."""
    for var in ("SADA_CLIPS_FFMPEG", "SADA_FFMPEG", "SADA_CLIPS_FFPROBE", "SADA_FFPROBE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(binaries.shutil, "which", lambda name: None)
    monkeypatch.setattr(binaries, "_SEARCH", ())


def _fake_exe(folder: Path, name: str) -> str:
    exe = folder / name
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    return str(exe)


def test_the_copy_shipped_with_the_desktop_app_is_the_one_run(no_machine_ffmpeg, monkeypatch, tmp_path):
    """The desktop app tells the engine where its own ffmpeg is; the engine must use it, not a bare `ffmpeg`."""
    shipped = _fake_exe(tmp_path, "ffmpeg-shipped")
    monkeypatch.setenv("SADA_CLIPS_FFMPEG", shipped)
    assert binaries.find_ffmpeg() == shipped
    assert binaries.ffmpeg() == shipped


def test_server_variable_and_path_are_read_too(no_machine_ffmpeg, monkeypatch, tmp_path):
    server = _fake_exe(tmp_path, "ffprobe-server")
    monkeypatch.setenv("SADA_FFPROBE", server)
    assert binaries.ffprobe() == server

    monkeypatch.delenv("SADA_FFPROBE")
    monkeypatch.setattr(binaries.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert binaries.find_ffmpeg() == "/usr/bin/ffmpeg"


def test_the_desktop_variable_wins_over_the_path(no_machine_ffmpeg, monkeypatch, tmp_path):
    shipped = _fake_exe(tmp_path, "ffmpeg-shipped")
    monkeypatch.setenv("SADA_CLIPS_FFMPEG", shipped)
    monkeypatch.setattr(binaries.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert binaries.ffmpeg() == shipped


def test_a_variable_pointing_nowhere_falls_back_on_the_path(no_machine_ffmpeg, monkeypatch, tmp_path):
    monkeypatch.setenv("SADA_CLIPS_FFMPEG", str(tmp_path / "gone"))
    monkeypatch.setattr(binaries.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert binaries.ffmpeg() == "/usr/bin/ffmpeg"


def test_without_ffmpeg_the_engine_says_so_instead_of_starting_a_command_that_cannot_run(no_machine_ffmpeg):
    assert binaries.find_ffmpeg() is None and binaries.find_ffprobe() is None
    with pytest.raises(RuntimeError, match="ffmpeg not found"):
        binaries.ffmpeg()
    with pytest.raises(RuntimeError, match="ffprobe not found"):
        binaries.ffprobe()


def test_no_engine_module_calls_ffmpeg_by_bare_name():
    """Every command the engine builds starts from `binaries`, so the shipped copy is always honoured."""
    bare = re.compile(r'^\s*"(ffmpeg|ffprobe)",\s*$|\[\s*"(ffmpeg|ffprobe)"', re.M)
    offenders = [p.name for p in PIPELINE.glob("*.py") if p.name != "binaries.py" and bare.search(p.read_text("utf-8"))]
    assert offenders == []


def test_the_clipping_app_has_no_media_tooling_of_its_own():
    """It never starts a process itself: cutting, probing and rendering all go through the engine."""
    own = [
        p.name for p in CLIPS_APP.glob("*.py") if re.search(r"\bsubprocess\b|\bshutil\.which\b", p.read_text("utf-8"))
    ]
    assert own == []


def test_the_engine_does_not_reach_into_the_back_office():
    """The engine is shared: it cannot depend on the server's back office, which the offline app does not have."""
    offenders = [p.name for p in PIPELINE.glob("*.py") if re.search(r"\bbackoffice\b", p.read_text("utf-8"))]
    assert offenders == []


def test_the_clipping_app_starts_without_the_back_office():
    """Offline: importing the app loads the engine and none of the server's back office."""
    code = "import sys, sada.clips_app.app; print(sorted(m for m in sys.modules if m.startswith('sada.backoffice')))"
    env = {**os.environ, "PYTHONPATH": str(PIPELINE.parents[1])}
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
    assert run.returncode == 0, run.stderr
    assert run.stdout.strip() == "[]"


def test_the_clipping_app_runs_the_server_engine_not_a_copy():
    assert jobs.clip_engine is clip_engine
    assert jobs.hab_engine is hab_engine
    assert not (CLIPS_APP / "paths.py").exists()  # the folders are the server's (`sada.paths`)


# ---------------------------------------------------------------- the mosque's colours


def test_brand_of_names_the_two_colours_as_the_engine_reads_them():
    assert clip_engine.brand_of("#1B4332", "#D4AF37") == {"green": "#1B4332", "gold": "#D4AF37"}
    assert clip_engine.brand_of(" #1B4332 ", None) == {"green": "#1B4332"}
    assert clip_engine.brand_of("", "  ") is None
    assert clip_engine.brand_of(None, None) is None


def test_brand_of_is_what_the_engine_turns_into_colours():
    gold, panel = clip_engine.brand_colours(clip_engine.brand_of("#102030", "#AABBCC"))
    assert gold == "&H00CCBBAA&"
    assert panel != clip_engine.PANEL
    assert clip_engine.brand_colours(clip_engine.brand_of(None, None)) == (clip_engine.GOLD, clip_engine.PANEL)


@pytest.fixture
def catalogue(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "settings", config.Settings(data_dir=tmp_path))
    init_db(f"sqlite:///{tmp_path / 'app.db'}")
    client = TestClient(app)
    mosque = client.post(
        "/api/mosques", json={"name": "Mosquée Test", "primary_color": "#1B4332", "accent_color": "#D4AF37"}
    ).json()["id"]
    source = tmp_path / "source.mp4"
    source.write_bytes(b"not a real video: the engine is stubbed")
    video = client.post(
        "/api/videos", json={"mosque_id": mosque, "title": "Khutba", "source_path": str(source)}
    ).json()["id"]
    return client, video


def test_the_clip_job_hands_the_mosque_colours_to_the_engine(catalogue, monkeypatch):
    """Before, the app sent `primary` / `accent`, which the engine does not read: the colours never applied."""
    client, video = catalogue
    clip = client.post("/api/clips", json={"video_id": video, "title": "Extrait", "start_s": 1.0, "end_s": 9.0}).json()[
        "id"
    ]
    seen = {}
    monkeypatch.setattr(clip_engine, "build_ass", lambda *a, **kw: seen.setdefault("ass", kw["brand"]))
    monkeypatch.setattr(clip_engine, "render_clip", lambda *a, **kw: seen.setdefault("render", kw["brand"]))
    with open_session() as db:
        job = Job(kind="clip_render", target_id=clip, status="queued", progress=0.0)
        db.add(job)
        db.commit()
        job_id = job.id

    jobs._run_clip_job(job_id)

    assert seen["ass"] == seen["render"] == {"green": "#1B4332", "gold": "#D4AF37"}
    with open_session() as db:
        assert db.get(Job, job_id).status == "done"


def test_the_preview_hands_the_mosque_colours_to_the_engine(catalogue, monkeypatch):
    client, video = catalogue
    seen = {}
    monkeypatch.setattr(hab_engine, "apercu", lambda *a, **kw: seen.update(kw))
    assert client.post(f"/api/videos/{video}/habillage/apercu").status_code == 200
    assert seen["brand"] == {"green": "#1B4332", "gold": "#D4AF37"}
    assert seen["mosquee"] == "Mosquée Test"
