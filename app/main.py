from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import ensure_directories, settings
from app.database import init_db
from app.routers import exams, proctor, proctoring, sessions


FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_directories()
    init_db()
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(exams.router)
app.include_router(sessions.router)
app.include_router(proctoring.router)
app.include_router(proctor.router)

ensure_directories()
app.mount("/snapshots", StaticFiles(directory=str(settings.snapshot_dir)), name="snapshots")
if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/api/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "eyesight-proctor"}


@app.get("/", include_in_schema=False)
def serve_index():
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/exam", include_in_schema=False)
def serve_exam():
    return FileResponse(FRONTEND_DIR / "exam.html")


@app.get("/proctor", include_in_schema=False)
def serve_proctor():
    return FileResponse(FRONTEND_DIR / "proctor.html")
