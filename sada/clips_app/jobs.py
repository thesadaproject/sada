"""File de jobs asynchrones pour rendu habillage et export de clips."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sqlalchemy import select

from ..pipeline import clips as clip_engine
from ..pipeline import habillage as hab_engine
from . import config, sada_client
from .db import open_session
from .models import Clip, Habillage, Job, Mosque, Video, utcnow_iso

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="sada-clips-job")


def _brand(mosque: Mosque | None) -> dict | None:
    """The mosque's two colours as the engine reads them (the engine's `green` and `gold`)."""
    return clip_engine.brand_of(mosque.primary_color, mosque.accent_color) if mosque else None


def serialize_job(j: Job) -> dict:
    return {
        "id": j.id,
        "kind": j.kind,
        "target_id": j.target_id,
        "status": j.status,
        "progress": j.progress,
        "output_path": j.output_path,
        "error": j.error,
        "created_at": j.created_at,
        "updated_at": j.updated_at,
    }


def _run_habillage_job(job_id: int) -> None:
    db = open_session()
    try:
        job = db.get(Job, job_id)
        if not job:
            return
        job.status = "running"
        job.progress = 5.0
        job.updated_at = utcnow_iso()
        db.commit()

        video = db.get(Video, job.target_id)
        if not video or not Path(video.source_path).is_file():
            raise FileNotFoundError("Source video not found")
        mosque = db.get(Mosque, video.mosque_id)
        hab = db.scalar(select(Habillage).where(Habillage.video_id == video.id))
        opts = json.loads(hab.options_json) if hab else hab_engine.normaliser({"title": video.title})

        out_dir = config.settings.data_dir / "output" / f"video_{video.id}"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_mp4 = out_dir / f"habillage_job_{job_id}.mp4"
        brand = _brand(mosque)

        def _on_progress(pct: float, *_args) -> None:
            try:
                job.progress = round(min(99.0, max(5.0, float(pct))), 1)
                job.updated_at = utcnow_iso()
                db.commit()
            except Exception:
                pass

        hab_engine.rendre(
            opts,
            video.source_path,
            str(out_mp4),
            mosquee=mosque.name if mosque else "Mosquée",
            brand=brand,
            logo=mosque.logo_path if mosque else None,
            progres=_on_progress,
        )

        if hab:
            hab.status = "done"
            hab.output_path = str(out_mp4)
            hab.updated_at = utcnow_iso()
        job.status = "done"
        job.progress = 100.0
        job.output_path = str(out_mp4)
        job.updated_at = utcnow_iso()
        db.commit()
    except Exception as exc:
        db.rollback()
        job = db.get(Job, job_id)
        if job:
            job.status = "failed"
            job.error = str(exc)
            job.updated_at = utcnow_iso()
            hab = db.scalar(select(Habillage).where(Habillage.video_id == job.target_id))
            if hab:
                hab.status = "failed"
                hab.updated_at = utcnow_iso()
            db.commit()
    finally:
        db.close()


def _run_clip_job(job_id: int) -> None:
    db = open_session()
    try:
        job = db.get(Job, job_id)
        if not job:
            return
        job.status = "running"
        job.progress = 10.0
        job.updated_at = utcnow_iso()
        db.commit()

        clip = db.get(Clip, job.target_id)
        if not clip:
            raise FileNotFoundError("Clip not found")
        video = db.get(Video, clip.video_id)
        if not video or not Path(video.source_path).is_file():
            raise FileNotFoundError("Source video not found")
        mosque = db.get(Mosque, video.mosque_id)

        out_dir = config.settings.data_dir / "output" / f"video_{video.id}" / "clips"
        out_dir.mkdir(parents=True, exist_ok=True)
        ass_path = out_dir / f"clip_{clip.id}_job_{job_id}.ass"
        out_mp4 = out_dir / f"clip_{clip.id}_job_{job_id}.mp4"
        brand = _brand(mosque)
        header = {
            "title": clip.title or video.title,
            "mosquee": mosque.name if mosque else "Mosquée",
            "speaker": video.speaker or "",
        }

        clip_engine.build_ass([], [], clip.start_s, clip.end_s, str(ass_path), header=header, brand=brand)
        clip_engine.render_clip(
            video.source_path,
            0.0,
            {"start": clip.start_s, "end": clip.end_s},
            str(ass_path),
            str(out_mp4),
            brand=brand,
            logo=mosque.logo_path if mosque else None,
        )

        clip.output_path = str(out_mp4)
        clip.updated_at = utcnow_iso()
        job.status = "done"
        job.progress = 100.0
        job.output_path = str(out_mp4)
        job.updated_at = utcnow_iso()
        db.commit()
    except Exception as exc:
        db.rollback()
        job = db.get(Job, job_id)
        if job:
            job.status = "failed"
            job.error = str(exc)
            job.updated_at = utcnow_iso()
            db.commit()
    finally:
        db.close()


def enqueue_habillage_render(video_id: int) -> dict:
    db = open_session()
    try:
        hab = db.scalar(select(Habillage).where(Habillage.video_id == video_id))
        if hab:
            hab.status = "rendering"
            hab.updated_at = utcnow_iso()
        job = Job(kind="habillage_render", target_id=video_id, status="queued", progress=0.0)
        db.add(job)
        db.commit()
        db.refresh(job)
        data = serialize_job(job)
        _executor.submit(_run_habillage_job, job.id)
        return data
    finally:
        db.close()


def enqueue_clip_render(clip_id: int) -> dict:
    db = open_session()
    try:
        job = Job(kind="clip_render", target_id=clip_id, status="queued", progress=0.0)
        db.add(job)
        db.commit()
        db.refresh(job)
        data = serialize_job(job)
        _executor.submit(_run_clip_job, job.id)
        return data
    finally:
        db.close()


def _run_sada_upload_job(job_id: int, file_path: Path, meta: dict) -> None:
    db = open_session()
    try:
        job = db.get(Job, job_id)
        if not job:
            return
        job.status = "running"
        job.progress = 5.0
        job.updated_at = utcnow_iso()
        db.commit()

        def _on_progress(p: float) -> None:
            try:
                j = db.get(Job, job_id)
                if j:
                    j.progress = round(min(99.0, max(5.0, float(p) * 100.0)), 1)
                    j.updated_at = utcnow_iso()
                    db.commit()
            except Exception:
                pass

        res = sada_client.upload_file(file_path, meta, on_progress=_on_progress)
        job = db.get(Job, job_id)
        if job:
            job.status = "done"
            job.progress = 100.0
            job.output_path = f"sada:{res.get('run') or ''}"
            job.updated_at = utcnow_iso()
            db.commit()
    except Exception as exc:
        db.rollback()
        job = db.get(Job, job_id)
        if job:
            job.status = "failed"
            job.error = str(exc)
            job.updated_at = utcnow_iso()
            db.commit()
    finally:
        db.close()


def enqueue_sada_upload(target_id: int, file_path: Path, meta: dict) -> dict:
    db = open_session()
    try:
        job = Job(kind="sada_upload", target_id=target_id, status="queued", progress=0.0)
        db.add(job)
        db.commit()
        db.refresh(job)
        data = serialize_job(job)
        _executor.submit(_run_sada_upload_job, job.id, file_path, meta)
        return data
    finally:
        db.close()
