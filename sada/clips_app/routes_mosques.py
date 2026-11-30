from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .models import Mosque

router = APIRouter(prefix="/api/mosques", tags=["mosques"])


class MosqueCreate(BaseModel):
    name: str
    primary_color: str | None = None
    accent_color: str | None = None
    logo_path: str | None = None


@router.get("")
def list_mosques(db: Session = Depends(get_db)) -> dict:
    rows = db.scalars(select(Mosque).order_by(Mosque.id)).all()
    return {
        "items": [
            {"id": m.id, "name": m.name, "primary_color": m.primary_color, "accent_color": m.accent_color}
            for m in rows
        ]
    }


@router.post("", status_code=201)
def create_mosque(body: MosqueCreate, db: Session = Depends(get_db)) -> dict:
    m = Mosque(
        name=body.name,
        primary_color=body.primary_color,
        accent_color=body.accent_color,
        logo_path=body.logo_path,
    )
    db.add(m)
    db.commit()
    db.refresh(m)
    return {"id": m.id, "name": m.name, "primary_color": m.primary_color, "accent_color": m.accent_color}


@router.get("/{mosque_id}")
def get_mosque(mosque_id: int, db: Session = Depends(get_db)) -> dict:
    m = db.get(Mosque, mosque_id)
    if not m:
        raise HTTPException(404, "Mosque not found")
    return {"id": m.id, "name": m.name, "primary_color": m.primary_color, "accent_color": m.accent_color}
