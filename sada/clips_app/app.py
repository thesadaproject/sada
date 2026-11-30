import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .db import init_db
from .routes_clips import router as clips_router
from .routes_habillage import router as habillage_router
from .routes_jobs import router as jobs_router
from .routes_mosques import router as mosques_router
from .routes_sada import router as sada_router
from .routes_videos import router as videos_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Sadā Clips & Habillage", version="0.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "sada-clips"}


app.include_router(mosques_router)
app.include_router(videos_router)
app.include_router(habillage_router)
app.include_router(clips_router)
app.include_router(jobs_router)
app.include_router(sada_router)

_web_env = os.getenv("SADA_CLIPS_WEB_DIR")
_web_dist = Path(_web_env) if _web_env else Path(__file__).resolve().parents[2] / "apps" / "clips" / "web" / "dist"
if _web_dist.is_dir():
    app.mount("/", StaticFiles(directory=str(_web_dist), html=True), name="web")
