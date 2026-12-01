"""InkVoice Studio FastAPI 应用入口与前端静态文件托管。"""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from inkvoice import db
from inkvoice.config import BASE_DIR
from inkvoice.jobs import job_manager
from inkvoice.routers import audio, cast, projects, script, settings


class _QuietPollingAccessFilter(logging.Filter):
    """过滤高频 200 OK GET 轮询访问日志，避免刷屏遮挡业务进度。"""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if '"GET /api/' in msg and ('" 200 ' in msg or '" 304 ' in msg):
            return False
        return True


@asynccontextmanager
async def lifespan(_app: FastAPI):
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", datefmt="%H:%M:%S")
    root_logger = logging.getLogger("inkvoice")
    if not root_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(fmt)
        root_logger.addHandler(handler)
        log_dir = BASE_DIR / "data" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_dir / "inkvoice.log",
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(fmt)
        root_logger.addHandler(file_handler)
    root_logger.setLevel(logging.INFO)
    root_logger.propagate = False
    access_logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _QuietPollingAccessFilter) for f in access_logger.filters):
        access_logger.addFilter(_QuietPollingAccessFilter())
    db.init_db()
    yield


app = FastAPI(
    title="墨声工坊 (InkVoice Studio)",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(settings.router)
app.include_router(projects.router)
app.include_router(cast.router)
app.include_router(script.router)
app.include_router(audio.router)


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "service": "inkvoice"}


@app.get("/api/jobs")
def list_jobs(project_id: str | None = None) -> dict:
    jobs = db.list_jobs(project_id=project_id)
    cleaned: list[dict] = []
    for j in jobs:
        if j.get("status") == "running" and not job_manager.is_active(j["id"]):
            updated = db.update_job(j["id"], status="cancelled", message="服务已重启，任务已中断")
            cleaned.append(updated or j)
        else:
            cleaned.append(j)
    return {"jobs": cleaned}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"job": job}


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    job = job_manager.cancel_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"job": job}


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str):
    if not db.get_job(job_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    return StreamingResponse(
        job_manager.subscribe(job_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


FRONTEND_DIST = BASE_DIR / "frontend" / "dist"
if FRONTEND_DIST.exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")
        candidate = (FRONTEND_DIST / full_path).resolve()
        if full_path and candidate.is_file() and str(candidate).startswith(str(FRONTEND_DIST.resolve())):
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")
