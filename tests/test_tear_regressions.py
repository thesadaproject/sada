"""Regression tests for bugs found by Tear model tests (tests/tear/jobs_host.py)."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from unittest import mock

import pytest

from sada import runs, upload
from sada.backoffice import import_video, importer
from sada.backoffice.jobs import Job, JobStatus, JsonFileStore


# --------------------------------------------------------------------------- jobs.py


def test_job_before_spawn_failure_does_not_leave_running(tmp_path: Path):
    """Bug 1: Job.start left status='en_cours' when before_spawn raised."""
    job = Job(JsonFileStore(lambda ref: tmp_path / f"{ref['id']}.json"), busy_message=lambda: "busy")
    ref = {"id": 1}

    def boom():
        raise RuntimeError("audit down")

    with pytest.raises(RuntimeError, match="audit down"):
        job.start(None, ref, lambda: None, before_spawn=boom, background=False)

    assert not job._active
    assert not job.is_running(None, ref)
    assert job.read(None, ref)["status"] == JobStatus.FAILED.value
    # Must be restartable immediately
    ran = []

    def ok_work() -> None:
        ran.append(1)
        job.mark_ready(None, ref)

    job.start(None, ref, ok_work, background=False)
    assert ran == [1] and job.read(None, ref)["status"] == JobStatus.READY.value


def test_job_uncaught_target_exception_marks_failed(tmp_path: Path):
    """Bug 1b: uncaught exception in target left JsonFileStore job stuck 'en_cours'."""
    job = Job(JsonFileStore(lambda ref: tmp_path / f"{ref['id']}.json"), busy_message=lambda: "busy")
    ref = {"id": 2}

    def crash():
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        job.start(None, ref, crash, background=False)

    assert not job._active
    assert not job.is_running(None, ref)
    assert job.read(None, ref)["status"] == JobStatus.FAILED.value


# --------------------------------------------------------------------------- import_video.py


def _mosque(tmp_path: Path) -> dict:
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    (tmp_path / "output").mkdir(parents=True, exist_ok=True)
    return {
        "id": 1,
        "slug": "test",
        "name": "Test",
        "state_dir": str(tmp_path / "state"),
        "output_dir": str(tmp_path / "output"),
        "publish_dir": str(tmp_path / "publish"),
    }


def test_chunked_upload_concurrent_same_offset_rejected(tmp_path: Path):
    """Bug 2: two concurrent envoi_morceau at the same offset both succeeded and corrupted data."""
    mosque = _mosque(tmp_path)
    uid = import_video.envoi_ouvrir(mosque, 1, {"filename": "dars.mp4", "kind": "dars"}, 100)["id"]

    async def run_pair():
        async def flux1():
            yield b"1" * 10
            await asyncio.sleep(0.02)
            yield b"1" * 10

        async def flux2():
            yield b"2" * 10
            await asyncio.sleep(0.02)
            yield b"2" * 10

        return await asyncio.gather(
            import_video.envoi_morceau(mosque, 1, uid, 0, flux1()),
            import_video.envoi_morceau(mosque, 1, uid, 0, flux2()),
            return_exceptions=True,
        )

    r1, r2 = asyncio.run(run_pair())
    oks = [r for r in (r1, r2) if isinstance(r, int)]
    errs = [r for r in (r1, r2) if isinstance(r, import_video.EnvoiDecale)]
    assert len(oks) == 1 and oks[0] == 20
    assert len(errs) == 1
    data = (tmp_path / "output" / ".envois" / uid / "data").read_bytes()
    assert data in (b"1" * 20, b"2" * 20)


def test_chunked_upload_finish_invalid_video_cleans_up_envois(tmp_path: Path):
    """Bug 3: envoi_finir deleted data via replace+rmtree(rid) but left orphan .envois/<id> causing 500."""
    mosque = _mosque(tmp_path)
    uid = import_video.envoi_ouvrir(mosque, 1, {"filename": "bad.mp4", "kind": "dars"}, 10)["id"]

    async def flux():
        yield b"not-a-vid!"

    assert asyncio.run(import_video.envoi_morceau(mosque, 1, uid, 0, flux())) == 10

    with mock.patch.object(import_video, "sonder", side_effect=import_video.ImportRefuse("invalid video")):
        with pytest.raises(import_video.ImportRefuse):
            import_video.envoi_finir(mosque, 1, uid, log=lambda _m: None)

    # Upload dir must not be left half-deleted (meta.json without data)
    envoi_dir = tmp_path / "output" / ".envois" / uid
    assert not envoi_dir.exists()
    # Subsequent status check must raise EnvoiInconnu (404), never FileNotFoundError (500)
    with pytest.raises(import_video.EnvoiInconnu):
        import_video.envoi_etat(mosque, 1, uid)


# --------------------------------------------------------------------------- upload.py


def test_upload_index_concurrent_noter_no_race(tmp_path: Path):
    """Bug 4: concurrent Index.noter raced on fixed uploads.tmp path."""
    idx = upload.Index(tmp_path / "uploads.json")
    files = []
    for i in range(6):
        p = tmp_path / f"rec_{i}.mkv"
        p.write_bytes(b"x" * (100 + i))
        files.append(p)

    errors: list[Exception] = []
    barrier = threading.Barrier(len(files))

    def worker(p: Path):
        barrier.wait(timeout=2)
        try:
            for _ in range(15):
                idx.noter(p, f"p/{p.name}")
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=worker, args=(p,)) for p in files]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=5)

    assert errors == []
    assert list(tmp_path.glob("*.tmp*")) == []
    reloaded = upload.Index(tmp_path / "uploads.json")
    for p in files:
        assert reloaded.deja(p) is True


def test_uploader_concurrent_same_file_uploaded_once(tmp_path: Path, monkeypatch):
    """Bug 5: concurrent Uploader.envoyer calls uploaded the same file twice."""
    f = tmp_path / "live.mkv"
    f.write_bytes(b"v" * 512)
    sent: list[str] = []
    lock = threading.Lock()
    gate = threading.Event()

    class SlowClient:
        def upload_file(self, path, bucket, key, ExtraArgs=None):
            gate.wait(0.05)
            with lock:
                sent.append(key)

    monkeypatch.setattr(upload, "client", lambda _t: SlowClient())
    up = upload.Uploader(
        {"bucket": "b", "prefix": "p/", "access_key": "a", "secret_key": "s"},
        index=upload.Index(tmp_path / "uploads.json"),
    )
    t1 = up.envoyer([f])
    t2 = up.envoyer([f])
    assert t1 is not None and t2 is not None
    up.attendre(5)
    t1.join(5)
    t2.join(5)
    assert sent == ["p/live.mkv"]


def test_upload_index_deja_on_deleted_file_returns_false(tmp_path: Path):
    """Bug 6: Index.deja raised FileNotFoundError when a previously indexed file was deleted."""
    f = tmp_path / "gone.mkv"
    f.write_bytes(b"abc")
    idx = upload.Index(tmp_path / "uploads.json")
    idx.noter(f, "p/gone.mkv")
    f.unlink()
    assert idx.deja(f) is False


# --------------------------------------------------------------------------- runs.py


def test_runs_write_is_atomic_for_concurrent_readers(tmp_path: Path):
    """Bug 7: runs.write truncated sessions.json in place, causing JSONDecodeError in concurrent readers."""
    rd = tmp_path / "20261210_120000"
    rd.mkdir()
    payload = {"run_id": "20261210_120000", "sessions": [{"index": i, "title": "t" * 200} for i in range(40)]}
    runs.write(rd, payload)
    stop = threading.Event()
    errors: list[Exception] = []

    def writer():
        for _ in range(100):
            runs.write(rd, payload)
        stop.set()

    def reader():
        while not stop.is_set():
            try:
                d = runs.load(rd / runs.SESSIONS)
                assert d["run_id"] == "20261210_120000"
            except Exception as e:  # noqa: BLE001
                errors.append(e)
                break

    tw = threading.Thread(target=writer)
    tr = threading.Thread(target=reader)
    tr.start()
    tw.start()
    tw.join(5)
    tr.join(5)
    assert errors == []
    assert list(rd.glob("*.tmp*")) == []


# --------------------------------------------------------------------------- importer.py


def test_extract_video_interrupted_does_not_leave_partial_final_file(tmp_path: Path, monkeypatch):
    """Bug 8: interrupted _extract_video left partial video.mp4 at final path, poisoning future runs."""
    rec = tmp_path / "live.mkv"
    rec.write_bytes(b"mkv")
    out = tmp_path / "video.mp4"

    def fake_run(cmd, **kw):
        Path(cmd[-1]).write_bytes(b"partial-corrupt")
        raise KeyboardInterrupt("killed")

    monkeypatch.setattr(importer, "_ffmpeg", lambda: "/usr/bin/ffmpeg")
    monkeypatch.setattr(importer.subprocess, "run", fake_run)
    with pytest.raises(KeyboardInterrupt):
        importer._extract_video(str(rec), 0.0, 10.0, out, log=lambda _m: None)

    assert not out.exists()
    assert list(tmp_path.glob("*.tmp*")) == []


def test_extract_video_zero_or_negative_duration_does_not_extract_unbounded(tmp_path: Path, monkeypatch):
    """Bug 9: _extract_video(start=10, end=10) omitted -t and extracted the whole remaining recording."""
    rec = tmp_path / "live.mkv"
    rec.write_bytes(b"mkv")
    out = tmp_path / "video.mp4"
    called = []

    def fake_run(cmd, **kw):
        called.append(cmd)
        Path(cmd[-1]).write_bytes(b"ok")

    monkeypatch.setattr(importer, "_ffmpeg", lambda: "/usr/bin/ffmpeg")
    monkeypatch.setattr(importer.subprocess, "run", fake_run)
    assert importer._extract_video(str(rec), 10.0, 10.0, out, log=lambda _m: None) is None
    assert importer._extract_video(str(rec), 15.0, 10.0, out, log=lambda _m: None) is None
    assert called == []
