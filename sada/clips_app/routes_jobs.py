from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .jobs import serialize_job
from .models import Job

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.get("")
def list_jobs(kind: str | None = None, status: str | None = None, db: Session = Depends(get_db)) -> dict:
    stmt = select(Job).order_by(Job.id.desc()).limit(100)
    if kind:
        stmt = stmt.where(Job.kind == kind)
    if status:
        stmt = stmt.where(Job.status == status)
    rows = db.scalars(stmt).all()
    return {"items": [serialize_job(j) for j in rows]}


@router.get("/{job_id}")
def get_job(job_id: int, db: Session = Depends(get_db)) -> dict:
    j = db.get(Job, job_id)
    if not j:
        raise HTTPException(404, "Job not found")
    return serialize_job(j)


@router.get("/{job_id}/download")
def download_job_output(job_id: int, db: Session = Depends(get_db)):
    j = db.get(Job, job_id)
    if not j or not j.output_path or not Path(j.output_path).is_file():
        raise HTTPException(404, "Job output not available")
    return FileResponse(j.output_path, media_type="video/mp4", filename=Path(j.output_path).name)
