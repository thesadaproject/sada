from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .jobs import enqueue_clip_render
from .models import Clip, Video

router = APIRouter(prefix="/api/clips", tags=["clips"])


class ClipCreate(BaseModel):
    video_id: int
    title: str | None = None
    start_s: float
    end_s: float


class ClipPatch(BaseModel):
    title: str | None = None
    start_s: float | None = None
    end_s: float | None = None
    decision: str | None = None


@router.get("")
def list_clips(video_id: int | None = None, db: Session = Depends(get_db)) -> dict:
    stmt = select(Clip).order_by(Clip.start_s)
    if video_id is not None:
        stmt = stmt.where(Clip.video_id == video_id)
    rows = db.scalars(stmt).all()
    return {
        "items": [
            {
                "id": c.id,
                "video_id": c.video_id,
                "title": c.title,
                "start_s": c.start_s,
                "end_s": c.end_s,
                "decision": c.decision,
                "output_path": c.output_path,
            }
            for c in rows
        ]
    }


@router.post("", status_code=201)
def create_clip(body: ClipCreate, db: Session = Depends(get_db)) -> dict:
    if not db.get(Video, body.video_id):
        raise HTTPException(404, "Video not found")
    if body.end_s <= body.start_s:
        raise HTTPException(400, "end_s must be greater than start_s")
    c = Clip(video_id=body.video_id, title=body.title, start_s=body.start_s, end_s=body.end_s)
    db.add(c)
    db.commit()
    db.refresh(c)
    return {
        "id": c.id,
        "video_id": c.video_id,
        "title": c.title,
        "start_s": c.start_s,
        "end_s": c.end_s,
        "decision": c.decision,
    }


@router.patch("/{clip_id}")
def patch_clip(clip_id: int, body: ClipPatch, db: Session = Depends(get_db)) -> dict:
    c = db.get(Clip, clip_id)
    if not c:
        raise HTTPException(404, "Clip not found")
    if body.title is not None:
        c.title = body.title
    if body.start_s is not None:
        c.start_s = body.start_s
    if body.end_s is not None:
        c.end_s = body.end_s
    if body.decision is not None:
        c.decision = body.decision
    db.commit()
    return {
        "id": c.id,
        "video_id": c.video_id,
        "title": c.title,
        "start_s": c.start_s,
        "end_s": c.end_s,
        "decision": c.decision,
    }


@router.delete("/{clip_id}", status_code=204)
def delete_clip(clip_id: int, db: Session = Depends(get_db)) -> None:
    c = db.get(Clip, clip_id)
    if not c:
        raise HTTPException(404, "Clip not found")
    db.delete(c)
    db.commit()


@router.post("/{clip_id}/rendu", status_code=202)
def render_clip(clip_id: int, db: Session = Depends(get_db)) -> dict:
    c = db.get(Clip, clip_id)
    if not c:
        raise HTTPException(404, "Clip not found")
    v = db.get(Video, c.video_id)
    if not v or not Path(v.source_path).is_file():
        raise HTTPException(404, "Source video not found")
    return enqueue_clip_render(clip_id)
