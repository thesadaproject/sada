"""Tear model tests for Sada back-office jobs, chunked video import, importer, runs, and S3 uploader."""

from __future__ import annotations

import asyncio
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sada import runs, upload  # noqa: E402
from sada.backoffice import import_video, importer  # noqa: E402
from sada.backoffice.jobs import Job, JsonFileStore  # noqa: E402
from tests.tear.host_proto import AssertFailure, TearTest, serve_tests  # noqa: E402

# --------------------------------------------------------------------------- 1. Job lifecycle


class JobLifecycleTest(TearTest):
    id = "job-lifecycle"
    description = "Job.start / before_spawn / crash recovery / concurrent claim invariants"
    max_steps = 16

    def open(self, seed: int, data_dir: str, bug: str | None = None) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="tear_job_"))
        self.job = Job(JsonFileStore(lambda ref: self._tmp / f"{ref['id']}.json"), busy_message=lambda: "busy")
        self.ref = {"id": 1}
        self.running_count = 0
        self.max_concurrent = 0

    def close(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def choices(self) -> list[dict[str, Any]]:
        return [
            {"action": {"op": "start_ok"}, "weight": 3},
            {"action": {"op": "start_fail_before_spawn"}, "weight": 2},
            {"action": {"op": "start_target_crash"}, "weight": 2},
            {"action": {"op": "start_concurrent_pair"}, "weight": 2},
            {"action": {"op": "inject_dead_pid"}, "weight": 1},
            {"action": {"op": "concurrent_store_writes"}, "weight": 2},
        ]

    def act(self, action: Any) -> Any:
        op = action["op"]
        if op == "start_ok":

            def target():
                self.job.mark_ready(None, self.ref)

            try:
                self.job.start(None, self.ref, target, background=False)
                return {"ok": True}
            except ValueError as e:
                return {"busy": str(e)}

        if op == "start_fail_before_spawn":

            def boom():
                raise RuntimeError("audit down")

            try:
                self.job.start(None, self.ref, lambda: None, before_spawn=boom, background=False)
                return {"ok": True}
            except RuntimeError:
                return {"before_spawn_failed": True}
            except ValueError as e:
                return {"busy": str(e)}

        if op == "start_target_crash":

            def crash():
                raise RuntimeError("unhandled crash")

            try:
                self.job.start(None, self.ref, crash, background=False)
                return {"ok": True}
            except RuntimeError:
                return {"target_crashed": True}
            except ValueError as e:
                return {"busy": str(e)}

        if op == "start_concurrent_pair":
            barrier = threading.Barrier(2)
            active_now = [0]
            peak = [0]
            lock = threading.Lock()
            results: list[str] = []

            def work():
                with lock:
                    active_now[0] += 1
                    peak[0] = max(peak[0], active_now[0])
                try:
                    self.job.mark_ready(None, self.ref)
                finally:
                    with lock:
                        active_now[0] -= 1

            def racer():
                barrier.wait(timeout=2)
                try:
                    self.job.start(None, self.ref, work, background=False)
                    with lock:
                        results.append("started")
                except ValueError:
                    with lock:
                        results.append("busy")

            ts = [threading.Thread(target=racer), threading.Thread(target=racer)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(timeout=5)
            self.max_concurrent = max(self.max_concurrent, peak[0])
            return {"results": sorted(results), "peak": peak[0]}

        if op == "inject_dead_pid":
            self.job.store.write(None, self.ref, None, None, {"status": "en_cours", "pid": 999999})
            return {"injected": True}

        if op == "concurrent_store_writes":
            barrier = threading.Barrier(4)

            def writer(i: int):
                barrier.wait(timeout=2)
                for j in range(10):
                    self.job.store.write(None, self.ref, None, None, {f"k{i}": j})

            ts = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(timeout=5)
            return {"done": True}

        return {}

    def snapshot(self) -> Any:
        row = self.job.read(None, self.ref)
        tmps = [p.name for p in self._tmp.glob("*.tmp*")]
        return {"status": row.get("status"), "active": bool(self.job._active), "tmps": tmps}

    def check(self) -> None:
        if self.max_concurrent > 1:
            raise AssertFailure(
                "double-run", f"job ran {self.max_concurrent} times concurrently", 1, self.max_concurrent
            )
        if self.job._active:
            raise AssertFailure("active-leaked", "_active not empty at rest", [], list(self.job._active))
        if self.job.is_running(None, self.ref):
            raise AssertFailure(
                "stuck-running",
                f"job is still 'en_cours' at rest with no active worker: {self.job.read(None, self.ref)}",
                "not en_cours",
                self.job.read(None, self.ref),
            )
        tmps = list(self._tmp.glob("*.tmp*"))
        if tmps:
            raise AssertFailure("temp-file-leak", f"temp files left behind: {[p.name for p in tmps]}")


# --------------------------------------------------------------------------- 2. Chunked video upload


class ChunkedUploadTest(TearTest):
    id = "chunked-upload"
    description = "import_video chunked upload: cancel, concurrent chunks, sonder failure cleanup"
    max_steps = 18

    def open(self, seed: int, data_dir: str, bug: str | None = None) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="tear_upload_"))
        self.mosque = {
            "id": 1,
            "slug": "test",
            "name": "Test",
            "state_dir": str(self._tmp / "state"),
            "output_dir": str(self._tmp / "output"),
            "publish_dir": str(self._tmp / "publish"),
        }
        (self._tmp / "state").mkdir(parents=True)
        (self._tmp / "output").mkdir(parents=True)
        self.uid: str | None = None
        self.size = 100
        self.expected_bytes = b""
        self.expected_alive = False

    def close(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def choices(self) -> list[dict[str, Any]]:
        if not self.uid:
            return [{"action": {"op": "open"}, "weight": 5}]
        return [
            {"action": {"op": "chunk_ok"}, "weight": 3},
            {"action": {"op": "chunk_bad_offset"}, "weight": 1},
            {"action": {"op": "chunk_too_big"}, "weight": 1},
            {"action": {"op": "chunk_concurrent_same_offset"}, "weight": 2},
            {"action": {"op": "status"}, "weight": 2},
            {"action": {"op": "finish_invalid_video"}, "weight": 2},
            {"action": {"op": "finish_valid_video"}, "weight": 2},
            {"action": {"op": "cancel"}, "weight": 1},
        ]

    def act(self, action: Any) -> Any:
        op = action["op"]
        if op == "open":
            res = import_video.envoi_ouvrir(self.mosque, 1, {"filename": "dars.mp4", "kind": "dars"}, self.size)
            self.uid = res["id"]
            self.expected_bytes = b""
            self.expected_alive = True
            return {"opened": True}

        assert self.uid is not None
        if op == "status":
            try:
                st = import_video.envoi_etat(self.mosque, 1, self.uid)
                return {"received": st["received"]}
            except import_video.EnvoiInconnu:
                self.expected_alive = False
                return {"unknown": True}
            except OSError as e:
                raise AssertFailure("unhandled-oserror", f"envoi_etat raised {type(e).__name__}: {e}") from e

        if op == "chunk_ok":
            rem = self.size - len(self.expected_bytes)
            if rem <= 0:
                return {"full": True}
            chunk = b"A" * min(50, rem)

            async def flux():
                yield chunk

            try:
                recu = asyncio.run(
                    import_video.envoi_morceau(self.mosque, 1, self.uid, len(self.expected_bytes), flux())
                )
                self.expected_bytes += chunk
                return {"received": recu}
            except (import_video.EnvoiInconnu, import_video.EnvoiDecale, import_video.ImportRefuse) as e:
                return {"err": type(e).__name__}
            except OSError as e:
                raise AssertFailure("unhandled-oserror", f"envoi_morceau raised {type(e).__name__}: {e}") from e

        if op == "chunk_bad_offset":

            async def flux():
                yield b"B" * 10

            try:
                asyncio.run(import_video.envoi_morceau(self.mosque, 1, self.uid, len(self.expected_bytes) + 1, flux()))
                return {"unexpected_ok": True}
            except (import_video.EnvoiInconnu, import_video.EnvoiDecale) as e:
                return {"err": type(e).__name__}
            except OSError as e:
                raise AssertFailure("unhandled-oserror", f"envoi_morceau raised {type(e).__name__}: {e}") from e

        if op == "chunk_too_big":

            async def flux():
                yield b"C" * 60
                yield b"C" * 60

            try:
                asyncio.run(import_video.envoi_morceau(self.mosque, 1, self.uid, len(self.expected_bytes), flux()))
                return {"unexpected_ok": True}
            except (import_video.EnvoiInconnu, import_video.EnvoiDecale, import_video.ImportRefuse) as e:
                return {"err": type(e).__name__}
            except OSError as e:
                raise AssertFailure("unhandled-oserror", f"envoi_morceau raised {type(e).__name__}: {e}") from e

        if op == "chunk_concurrent_same_offset":
            rem = self.size - len(self.expected_bytes)
            if rem < 20:
                return {"skip": True}
            off = len(self.expected_bytes)
            uid = self.uid

            async def run_pair():
                async def flux1():
                    yield b"1" * 10
                    await asyncio.sleep(0.01)
                    yield b"1" * 10

                async def flux2():
                    yield b"2" * 10
                    await asyncio.sleep(0.01)
                    yield b"2" * 10

                return await asyncio.gather(
                    import_video.envoi_morceau(self.mosque, 1, uid, off, flux1()),
                    import_video.envoi_morceau(self.mosque, 1, uid, off, flux2()),
                    return_exceptions=True,
                )

            r1, r2 = asyncio.run(run_pair())
            ok_count = sum(1 for r in (r1, r2) if isinstance(r, int))
            if ok_count == 2:
                raise AssertFailure(
                    "concurrent-chunk-corruption",
                    f"two concurrent chunks at offset {off} both succeeded: {r1}, {r2}",
                    1,
                    2,
                )
            if ok_count == 1:
                # Sync expected_bytes from actual valid winner
                winner = b"1" * 20 if isinstance(r1, int) else b"2" * 20
                self.expected_bytes += winner
            return {"ok_count": ok_count}

        if op == "finish_invalid_video":
            with mock.patch.object(import_video, "sonder", side_effect=import_video.ImportRefuse("invalid video")):
                try:
                    import_video.envoi_finir(self.mosque, 1, self.uid, log=lambda _m: None)
                    return {"ok": True}
                except import_video.ImportRefuse:
                    # After sonder rejects, the upload must either still have its data file intact
                    # or be cleanly removed (never half-deleted!).
                    self.expected_alive = False
                    return {"refused": True}
                except (import_video.EnvoiInconnu, import_video.EnvoiDecale) as e:
                    return {"err": type(e).__name__}
                except OSError as e:
                    raise AssertFailure("unhandled-oserror", f"envoi_finir raised {type(e).__name__}: {e}") from e

        if op == "finish_valid_video":
            with mock.patch.object(import_video, "sonder", return_value=2.0):
                try:
                    rid = import_video.envoi_finir(self.mosque, 1, self.uid, log=lambda _m: None)
                    self.expected_alive = False
                    self.uid = None
                    return {"run": rid}
                except (import_video.EnvoiInconnu, import_video.EnvoiDecale, import_video.ImportRefuse) as e:
                    return {"err": type(e).__name__}
                except OSError as e:
                    raise AssertFailure("unhandled-oserror", f"envoi_finir raised {type(e).__name__}: {e}") from e

        if op == "cancel":
            try:
                import_video.envoi_annuler(self.mosque, 1, self.uid)
                self.expected_alive = False
                self.uid = None
                return {"cancelled": True}
            except import_video.EnvoiInconnu:
                self.expected_alive = False
                self.uid = None
                return {"unknown": True}

        return {}

    def snapshot(self) -> Any:
        envois_dir = self._tmp / "output" / ".envois"
        dirs = [p.name for p in envois_dir.iterdir()] if envois_dir.exists() else []
        return {"uid": self.uid, "envois": dirs}

    def check(self) -> None:
        envois_dir = self._tmp / "output" / ".envois"
        if envois_dir.exists():
            for d in envois_dir.iterdir():
                if not d.is_dir():
                    continue
                # Invariant: every existing upload dir MUST have both meta.json and data
                if (d / "meta.json").exists() and not (d / "data").exists():
                    raise AssertFailure(
                        "orphan-upload-missing-data",
                        f"upload dir {d.name} has meta.json but missing data file",
                    )
                if self.uid and d.name == self.uid and (d / "data").exists():
                    actual = (d / "data").read_bytes()
                    if len(actual) > self.size:
                        raise AssertFailure("upload-overflow", f"data size {len(actual)} > {self.size}")
                    if actual != self.expected_bytes:
                        raise AssertFailure(
                            "upload-data-corrupted",
                            f"data mismatch: len={len(actual)} expected={len(self.expected_bytes)}",
                        )


# --------------------------------------------------------------------------- 3. Uploader concurrency


class UploaderConcurrencyTest(TearTest):
    id = "uploader-concurrency"
    description = "sada.upload.Uploader and Index under concurrent sends and file deletion"
    max_steps = 12

    def open(self, seed: int, data_dir: str, bug: str | None = None) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="tear_s3_"))
        self.index_path = self._tmp / "uploads.json"
        self.files = [self._tmp / f"rec_{i}.mkv" for i in range(3)]
        for i, f in enumerate(self.files):
            f.write_bytes(f"data-{i}".encode() * 100)
        self.target = {"bucket": "b", "prefix": "p/", "access_key": "a", "secret_key": "s"}
        self.uploads_log: list[str] = []
        self.log_lock = threading.Lock()
        self.errors: list[str] = []
        self.index = upload.Index(self.index_path)
        self.uploader = upload.Uploader(self.target, index=self.index, log=self._on_log)

    def _on_log(self, msg: str) -> None:
        if "failed" in msg or "cannot send" in msg:
            with self.log_lock:
                self.errors.append(msg)

    def close(self) -> None:
        self.uploader.attendre(5)
        shutil.rmtree(self._tmp, ignore_errors=True)

    def choices(self) -> list[dict[str, Any]]:
        return [
            {"action": {"op": "concurrent_same_file"}, "weight": 3},
            {"action": {"op": "concurrent_distinct_files"}, "weight": 3},
            {"action": {"op": "deja_deleted_file"}, "weight": 2},
        ]

    def act(self, action: Any) -> Any:
        op = action["op"]
        slow_gate = threading.Event()

        class FakeClient:
            def __init__(self, log_list, lock):
                self._log = log_list
                self._lock = lock

            def upload_file(self, path, bucket, key, ExtraArgs=None):
                slow_gate.wait(0.02)
                with self._lock:
                    self._log.append(key)

        if op == "concurrent_same_file":
            self.uploads_log.clear()
            self.errors.clear()
            f = self.files[0]
            # Make sure it's fresh (not yet in index)
            f.write_bytes(f.read_bytes() + b"x")
            with mock.patch.object(upload, "client", lambda _t: FakeClient(self.uploads_log, self.log_lock)):
                t1 = self.uploader.envoyer([f])
                t2 = self.uploader.envoyer([f])
                if t1:
                    t1.join(5)
                if t2:
                    t2.join(5)
            if len(self.uploads_log) > 1:
                raise AssertFailure(
                    "duplicate-concurrent-upload",
                    f"same file uploaded {len(self.uploads_log)} times concurrently: {self.uploads_log}",
                    1,
                    len(self.uploads_log),
                )
            if self.errors:
                raise AssertFailure("upload-index-error", f"unexpected errors: {self.errors}")
            return {"uploaded": len(self.uploads_log)}

        if op == "concurrent_distinct_files":
            self.errors.clear()
            for f in self.files:
                f.write_bytes(f.read_bytes() + b"y")
            with mock.patch.object(upload, "client", lambda _t: FakeClient(self.uploads_log, self.log_lock)):
                threads = [self.uploader.envoyer([f]) for f in self.files]
                for t in threads:
                    if t:
                        t.join(5)
            if self.errors:
                raise AssertFailure("concurrent-index-race", f"errors during concurrent uploads: {self.errors}")
            return {"ok": True}

        if op == "deja_deleted_file":
            gone = self._tmp / "gone.mkv"
            gone.write_bytes(b"hello")
            self.index.noter(gone, "p/gone.mkv")
            gone.unlink()
            try:
                res = self.index.deja(gone)
                if res:
                    raise AssertFailure("deja-true-on-deleted", "deja() returned True for deleted file")
                return {"deja": res}
            except FileNotFoundError as e:
                raise AssertFailure("deja-crashed-on-deleted", f"Index.deja raised FileNotFoundError: {e}") from e

        return {}

    def check(self) -> None:
        tmps = list(self._tmp.glob("*.tmp*"))
        if tmps:
            raise AssertFailure("upload-tmp-leak", f"temp files left behind: {[p.name for p in tmps]}")


# --------------------------------------------------------------------------- 4. Importer & runs


class ImporterRunsTest(TearTest):
    id = "importer-runs"
    description = "sada.runs atomic write/load & importer._extract_video temp-file / partial-write safety"
    max_steps = 10

    def open(self, seed: int, data_dir: str, bug: str | None = None) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="tear_imp_"))
        self.run_dir = self._tmp / "20261210_120000"
        self.run_dir.mkdir(parents=True)
        runs.write(self.run_dir, {"run_id": "20261210_120000", "sessions": [{"index": 0, "status": "done"}]})
        self.rec = self._tmp / "live.mkv"
        self.rec.write_bytes(b"fake-mkv-bytes")

    def close(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def choices(self) -> list[dict[str, Any]]:
        return [
            {"action": {"op": "concurrent_runs_write_read"}, "weight": 3},
            {"action": {"op": "extract_video_partial_on_sigkill"}, "weight": 2},
            {"action": {"op": "slate_video_zero_duration"}, "weight": 2},
        ]

    def act(self, action: Any) -> Any:
        op = action["op"]
        if op == "concurrent_runs_write_read":
            stop = threading.Event()
            read_errors: list[str] = []
            payload = {"run_id": "20261210_120000", "sessions": [{"index": i, "title": "x" * 200} for i in range(40)]}

            def writer():
                for _ in range(80):
                    runs.write(self.run_dir, payload)
                stop.set()

            def reader():
                while not stop.is_set():
                    try:
                        d = runs.load(self.run_dir / runs.SESSIONS)
                        if d.get("run_id") != "20261210_120000":
                            read_errors.append(f"bad payload: {d}")
                    except (ValueError, OSError) as e:
                        read_errors.append(f"{type(e).__name__}: {e}")
                        break

            tw = threading.Thread(target=writer)
            tr = threading.Thread(target=reader)
            tr.start()
            tw.start()
            tw.join(5)
            tr.join(5)
            if read_errors:
                raise AssertFailure("non-atomic-runs-write", f"concurrent reader saw torn write: {read_errors[0]}")
            return {"ok": True}

        if op == "extract_video_partial_on_sigkill":
            out = self._tmp / "video.mp4"
            out.unlink(missing_ok=True)

            # Simulate ffmpeg writing partial bytes then being killed (or raising BaseException)
            def fake_run(cmd, **kw):
                target_path = Path(cmd[-1])
                target_path.write_bytes(b"partial-corrupt-mp4")
                raise KeyboardInterrupt("killed")

            with mock.patch.object(importer, "_ffmpeg", return_value="/usr/bin/ffmpeg"):
                with mock.patch.object(importer.subprocess, "run", side_effect=fake_run):
                    try:
                        importer._extract_video(str(self.rec), 0.0, 10.0, out, log=lambda _m: None)
                    except KeyboardInterrupt:
                        pass
            if out.exists():
                raise AssertFailure(
                    "partial-video-left-as-final",
                    f"interrupted _extract_video left partial file at final path {out.name} ({out.stat().st_size} bytes)",
                )
            return {"clean": True}

        if op == "slate_video_zero_duration":
            out = self._tmp / "slate.mp4"
            out.unlink(missing_ok=True)
            seen_cmds: list[list[str]] = []

            def fake_run(cmd, **kw):
                seen_cmds.append(list(cmd))
                Path(cmd[-1]).write_bytes(b"ok")

            with mock.patch.object(importer, "_ffmpeg", return_value="/usr/bin/ffmpeg"):
                with mock.patch.object(importer.subprocess, "run", side_effect=fake_run):
                    res = importer._extract_video(str(self.rec), 10.0, 10.0, out, log=lambda _m: None)
            if res is not None and "-t" not in seen_cmds[0]:
                raise AssertFailure(
                    "zero-dur-unbounded-extract",
                    f"_extract_video(start=10.0, end=10.0) omitted -t and extracted unbounded: {seen_cmds[0]}",
                )
            return {"res": res}

        return {}

    def check(self) -> None:
        tmps = list(self.run_dir.glob("*.tmp*")) + list(self._tmp.glob("*.tmp*"))
        if tmps:
            raise AssertFailure("tmp-file-leak", f"temp files left behind: {[p.name for p in tmps]}")


if __name__ == "__main__":
    serve_tests(
        [
            JobLifecycleTest(),
            ChunkedUploadTest(),
            UploaderConcurrencyTest(),
            ImporterRunsTest(),
        ]
    )
