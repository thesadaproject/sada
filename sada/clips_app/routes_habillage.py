import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..pipeline import clips as clip_engine
from ..pipeline import habillage as hab_engine
from . import config
from .db import get_db
from .jobs import enqueue_habillage_render
from .models import Habillage, Mosque, Video

router = APIRouter(prefix="/api/videos/{video_id}/habillage", tags=["habillage"])


class HabillageUpdate(BaseModel):
    options: dict


def _get_or_create(db: Session, video: Video) -> Habillage:
    h = db.scalar(select(Habillage).where(Habillage.video_id == video.id))
    if not h:
        defaults = {"title": video.title, "speaker": video.speaker or "", "lower_on": bool(video.speaker)}
        h = Habillage(
            video_id=video.id,
            options_json=json.dumps(hab_engine.normaliser(defaults), ensure_ascii=False),
        )
        db.add(h)
        db.commit()
        db.refresh(h)
    return h


@router.get("")
def habillage_etat(video_id: int, db: Session = Depends(get_db)) -> dict:
    v = db.get(Video, video_id)
    if not v:
        return {"video_id": video_id, "status": "draft", "options": hab_engine.normaliser({})}
    h = _get_or_create(db, v)
    return {
        "video_id": video_id,
        "status": h.status,
        "options": json.loads(h.options_json),
        "output_path": h.output_path,
    }


@router.put("")
def habillage_update(video_id: int, body: HabillageUpdate, db: Session = Depends(get_db)) -> dict:
    v = db.get(Video, video_id)
    if not v:
        raise HTTPException(404, "Video not found")
    opts = hab_engine.normaliser(body.options)
    try:
        hab_engine.verifier(opts)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    h = _get_or_create(db, v)
    h.options_json = json.dumps(opts, ensure_ascii=False)
    db.commit()
    return {"video_id": video_id, "status": h.status, "options": opts}


@router.post("/apercu")
def habillage_apercu(video_id: int, db: Session = Depends(get_db)) -> dict:
    v = db.get(Video, video_id)
    if not v or not Path(v.source_path).is_file():
        raise HTTPException(404, "Source video not found")
    m = db.get(Mosque, v.mosque_id)
    h = _get_or_create(db, v)
    opts = json.loads(h.options_json)
    out_dir = config.settings.data_dir / "output" / f"video_{video_id}"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_jpg = out_dir / "apercu.jpg"
    brand = clip_engine.brand_of(m.primary_color, m.accent_color) if m else None
    hab_engine.apercu(opts, v.source_path, str(out_jpg), mosquee=m.name if m else "Mosquée", brand=brand)
    return {
        "video_id": video_id,
        "preview_path": str(out_jpg),
        "preview_url": f"/api/videos/{video_id}/habillage/apercu.jpg",
    }


@router.get("/apercu.jpg")
def habillage_apercu_image(video_id: int):
    out_jpg = config.settings.data_dir / "output" / f"video_{video_id}" / "apercu.jpg"
    if not out_jpg.is_file():
        raise HTTPException(404, "Preview not generated")
    return FileResponse(out_jpg, media_type="image/jpeg")


@router.post("/rendu", status_code=202)
def habillage_rendu(video_id: int, db: Session = Depends(get_db)) -> dict:
    v = db.get(Video, video_id)
    if not v or not Path(v.source_path).is_file():
        raise HTTPException(404, "Source video not found")
    _get_or_create(db, v)
    return enqueue_habillage_render(video_id)
