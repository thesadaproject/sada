"""Routes de connexion à une instance Sadā et de téléversement."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import sada_client
from .db import get_db, open_session
from .models import Job, Video, utcnow_iso

router = APIRouter(prefix="/api/sada", tags=["sada"])
_upload_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="sada-upload")


class SadaConnectRequest(BaseModel):
    url: str
    username: str
    password: str
    mosque_id: int | None = None


class SadaMosqueRequest(BaseModel):
    mosque_id: int


class SadaUploadRequest(BaseModel):
    job_id: int | None = None
    video_id: int | None = None
    kind: str = "dars"
    title: str | None = None
    speaker: str | None = None
    date: str | None = None


def _serialize_job(j: Job) -> dict:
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


@router.get("/status")
def sada_status() -> dict:
    return sada_client.get_status()


@router.post("/connect")
def sada_connect(body: SadaConnectRequest) -> dict:
    try:
        return sada_client.connect(body.url, body.username, body.password, body.mosque_id)
    except sada_client.SadaError as e:
        raise HTTPException(e.status_code, str(e)) from e


@router.post("/mosque")
def sada_select_mosque(body: SadaMosqueRequest) -> dict:
    try:
        return sada_client.select_mosque(body.mosque_id)
    except sada_client.SadaError as e:
        raise HTTPException(e.status_code, str(e)) from e


@router.post("/disconnect")
def sada_disconnect() -> dict:
    return sada_client.disconnect()


def _run_upload_job(job_id: int, file_path: Path, meta: dict) -> None:
    db = open_session()
    try:
        job = db.get(Job, job_id)
        if not job:
            return
        job.status = "running"
        job.progress = 0.05
        job.updated_at = utcnow_iso()
        db.commit()

        def _on_progress(p: float) -> None:
            j = db.get(Job, job_id)
            if j:
                j.progress = round(p, 3)
                j.updated_at = utcnow_iso()
                db.commit()

        res = sada_client.upload_file(file_path, meta, on_progress=_on_progress)
        job = db.get(Job, job_id)
        if job:
            job.status = "done"
            job.progress = 1.0
            job.output_path = f"sada:{res.get('run') or ''}"
            job.updated_at = utcnow_iso()
            db.commit()
    except Exception as exc:
        job = db.get(Job, job_id)
        if job:
            job.status = "failed"
            job.error = str(exc)
            job.updated_at = utcnow_iso()
            db.commit()
    finally:
        db.close()


@router.post("/upload", status_code=202)
def sada_upload(body: SadaUploadRequest, db: Annotated[Session, Depends(get_db)]) -> dict:
    try:
        sada_client.require_connection()
    except sada_client.SadaError as e:
        raise HTTPException(e.status_code, str(e)) from e

    file_path: Path | None = None
    target_id: int = 0
    default_title = ""
    default_speaker = ""

    if body.job_id is not None:
        src_job = db.get(Job, body.job_id)
        if not src_job or src_job.status != "done" or not src_job.output_path:
            raise HTTPException(404, "Rendu introuvable ou non terminé.")
        file_path = Path(src_job.output_path)
        target_id = src_job.id
        default_title = file_path.stem
    elif body.video_id is not None:
        v = db.get(Video, body.video_id)
        if not v:
            raise HTTPException(404, "Vidéo introuvable.")
        file_path = Path(v.source_path)
        target_id = v.id
        default_title = v.title
        default_speaker = v.speaker or ""
    else:
        raise HTTPException(400, "Précisez job_id ou video_id.")

    if not file_path.is_file():
        raise HTTPException(404, "Fichier vidéo introuvable sur le disque.")

    meta = {
        "filename": file_path.name,
        "kind": body.kind or "dars",
        "title": (body.title or default_title or file_path.stem).strip(),
        "speaker": (body.speaker if body.speaker is not None else default_speaker).strip(),
        "date": (body.date or "").strip(),
    }

    job = Job(kind="sada_upload", target_id=target_id, status="pending", progress=0.0)
    db.add(job)
    db.commit()
    db.refresh(job)
    _upload_executor.submit(_run_upload_job, job.id, file_path, meta)
    return _serialize_job(job)
