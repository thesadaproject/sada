import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..pipeline import habillage as hab_engine
from . import config
from .db import get_db
from .models import Mosque, Video

router = APIRouter(prefix="/api/videos", tags=["videos"])


class VideoCreate(BaseModel):
    mosque_id: int
    title: str
    source_path: str
    speaker: str | None = None


def _serialize_video(v: Video) -> dict:
    return {
        "id": v.id,
        "mosque_id": v.mosque_id,
        "title": v.title,
        "speaker": v.speaker,
        "source_path": v.source_path,
        "duration_s": v.duration_s,
        "status": v.status,
    }


def _probe_duration(path: str) -> float | None:
    if not Path(path).is_file():
        return None
    try:
        return hab_engine.sonder(path).duree
    except Exception:
        return None


@router.get("")
def list_videos(db: Session = Depends(get_db)) -> dict:
    rows = db.scalars(select(Video).order_by(Video.id.desc())).all()
    return {"items": [_serialize_video(v) for v in rows]}


@router.get("/{video_id}")
def get_video(video_id: int, db: Session = Depends(get_db)) -> dict:
    v = db.get(Video, video_id)
    if not v:
        raise HTTPException(404, "Video not found")
    return _serialize_video(v)


@router.post("", status_code=201)
def create_video(body: VideoCreate, db: Session = Depends(get_db)) -> dict:
    if not db.get(Mosque, body.mosque_id):
        raise HTTPException(404, "Mosque not found")
    duration_s = _probe_duration(body.source_path)
    v = Video(
        mosque_id=body.mosque_id,
        title=body.title,
        speaker=body.speaker,
        source_path=body.source_path,
        duration_s=duration_s,
        status="ready" if duration_s else "uploaded",
    )
    db.add(v)
    db.commit()
    db.refresh(v)
    return _serialize_video(v)


@router.post("/upload", status_code=201)
def upload_video(
    mosque_id: int = Form(...),
    title: str = Form(...),
    speaker: str | None = Form(None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> dict:
    if not db.get(Mosque, mosque_id):
        raise HTTPException(404, "Mosque not found")
    uploads_dir = config.settings.data_dir / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(file.filename or "video.mp4").suffix or ".mp4"
    dest = uploads_dir / f"{uuid.uuid4().hex}{suffix}"
    with dest.open("wb") as out:
        shutil.copyfileobj(file.file, out)
    duration_s = _probe_duration(str(dest))
    v = Video(
        mosque_id=mosque_id,
        title=title,
        speaker=speaker,
        source_path=str(dest),
        duration_s=duration_s,
        status="ready" if duration_s else "uploaded",
    )
    db.add(v)
    db.commit()
    db.refresh(v)
    return _serialize_video(v)
