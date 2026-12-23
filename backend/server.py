"""FastAPI backend for the YouTube Playlist -> MP3 web application.

Reuses the existing multithreaded `app.downloader.PlaylistDownloader` and
`app.ffmpeg_checker` modules, exposing clean REST endpoints for a static
frontend hosted on GitHub Pages.
"""

from __future__ import annotations

import base64
import os
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import yt_dlp
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import APP_VERSION
from app.downloader import DownloadStats, PlaylistDownloader
from app.ffmpeg_checker import check_ffmpeg


JOB_TTL_SECONDS = int(os.environ.get("JOB_TTL_MINUTES", "30")) * 60
MAX_ACTIVE_JOBS = int(os.environ.get("MAX_ACTIVE_JOBS", "3"))
TEMP_ROOT = Path(tempfile.gettempdir()) / "yt_music_dl_jobs"
TEMP_ROOT.mkdir(parents=True, exist_ok=True)
DOCS_DIR = Path(__file__).resolve().parent.parent / "docs"


class CreateJobRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=2048)
    quality_kbps: Literal["192", "320"] = "192"
    max_workers: int = Field(default=3, ge=1, le=4)


@dataclass
class JobRecord:
    job_id: str
    url: str
    quality_kbps: str
    max_workers: int
    output_dir: Path
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    status: Literal["queued", "running", "completed", "cancelled", "failed"] = "queued"
    status_text: str = "En cola..."
    stats: DownloadStats = field(default_factory=DownloadStats)
    logs: list[str] = field(default_factory=list)
    downloader: PlaylistDownloader | None = None
    zip_path: Path | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def append_log(self, message: str) -> None:
        timestamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
        with self.lock:
            self.logs.append(f"[{timestamp}] {message}")
            if len(self.logs) > 400:
                self.logs = self.logs[-400:]
            self.updated_at = time.time()

    def list_mp3_files(self) -> list[dict[str, object]]:
        if not self.output_dir.exists():
            return []
        files: list[dict[str, object]] = []
        for path in sorted(self.output_dir.glob("*.mp3"), key=lambda p: p.name.lower()):
            if path.is_file():
                try:
                    size_bytes = path.stat().st_size
                except OSError:
                    size_bytes = 0
                files.append(
                    {
                        "name": path.name,
                        "size_bytes": size_bytes,
                    }
                )
        return files

    def to_dict(self) -> dict[str, object]:
        with self.lock:
            stats = self.stats
            files = self.list_mp3_files()
            return {
                "job_id": self.job_id,
                "status": self.status,
                "status_text": self.status_text,
                "quality_kbps": self.quality_kbps,
                "max_workers": self.max_workers,
                "stats": {
                    "total": stats.total,
                    "completed": stats.completed,
                    "downloaded": stats.downloaded,
                    "skipped_existing": stats.skipped_existing,
                    "skipped_unavailable": stats.skipped_unavailable,
                    "failed": stats.failed,
                    "remaining": stats.remaining,
                    "progress_fraction": round(stats.progress_fraction, 4),
                    "cancelled": stats.cancelled,
                },
                "logs": list(self.logs),
                "files": files,
                "file_count": len(files),
            }


_jobs: dict[str, JobRecord] = {}
_jobs_lock = threading.Lock()


def _cleanup_job_files(job: JobRecord) -> None:
    try:
        if job.zip_path and job.zip_path.exists():
            job.zip_path.unlink(missing_ok=True)
    except OSError:
        pass
    try:
        if job.output_dir.exists():
            shutil.rmtree(job.output_dir, ignore_errors=True)
    except OSError:
        pass


def _cleanup_expired_jobs() -> None:
    now = time.time()
    expired_ids: list[str] = []
    with _jobs_lock:
        for job_id, job in _jobs.items():
            if job.status in {"completed", "cancelled", "failed"}:
                if now - job.updated_at > JOB_TTL_SECONDS:
                    expired_ids.append(job_id)
        expired_jobs = [_jobs.pop(job_id) for job_id in expired_ids]

    for job in expired_jobs:
        _cleanup_job_files(job)


def _normalize_youtube_url(raw_url: str) -> str:
    url = raw_url.strip()
    if url.startswith(
        ("www.youtube.com/", "youtube.com/", "youtu.be/", "music.youtube.com/")
    ):
        url = f"https://{url}"
    if not url.startswith(("http://", "https://")):
        raise HTTPException(
            status_code=400,
            detail="Por favor ingresa un enlace válido de YouTube (playlist o video).",
        )
    return url


def _prepare_job_cookiefile(output_dir: Path) -> str | None:
    """Copy configured YouTube cookies (Render Secret File or env var) to a writable job file."""
    target = output_dir / ".cookies.txt"

    env_b64 = os.environ.get("YOUTUBE_COOKIES_B64", "").strip()
    if env_b64:
        try:
            decoded = base64.b64decode(env_b64).decode("utf-8")
            target.write_text(decoded, encoding="utf-8")
            return str(target)
        except Exception:  # noqa: BLE001
            pass

    env_raw = os.environ.get("YOUTUBE_COOKIES", "").strip()
    if env_raw:
        target.write_text(env_raw, encoding="utf-8")
        return str(target)

    candidate_paths = [
        os.environ.get("YOUTUBE_COOKIES_FILE", "").strip(),
        "/etc/secrets/cookies.txt",
    ]
    for raw_path in candidate_paths:
        if raw_path:
            source = Path(raw_path)
            if source.is_file():
                shutil.copyfile(source, target)
                return str(target)
    return None


def _run_job(job: JobRecord, ffmpeg_dir: str | None) -> None:
    with job.lock:
        job.status = "running"
        job.status_text = "Analizando enlace de YouTube..."
        job.updated_at = time.time()

    def on_log(msg: str) -> None:
        job.append_log(msg)

    def on_status(msg: str) -> None:
        with job.lock:
            job.status_text = msg
            job.updated_at = time.time()

    def on_progress(stats: DownloadStats) -> None:
        with job.lock:
            job.stats = stats
            job.updated_at = time.time()

    def on_finished(stats: DownloadStats) -> None:
        with job.lock:
            job.stats = stats
            if stats.cancelled:
                job.status = "cancelled"
            elif stats.total == 0 or (stats.downloaded == 0 and stats.failed > 0):
                job.status = "failed"
            else:
                job.status = "completed"
            job.updated_at = time.time()

    cookiefile = _prepare_job_cookiefile(job.output_dir)

    downloader = PlaylistDownloader(
        url=job.url,
        output_dir=job.output_dir,
        quality_kbps=job.quality_kbps,
        max_workers=job.max_workers,
        ffmpeg_dir=ffmpeg_dir,
        cookiefile=cookiefile,
        on_log=on_log,
        on_status=on_status,
        on_progress=on_progress,
        on_finished=on_finished,
    )
    with job.lock:
        job.downloader = downloader

    try:
        downloader.run()
    except Exception as exc:  # noqa: BLE001
        job.append_log(f"Error inesperado del servidor: {exc}")
        with job.lock:
            job.status = "failed"
            job.status_text = "Error inesperado al procesar la descarga."
            job.updated_at = time.time()


def _get_job_or_404(job_id: str) -> JobRecord:
    _cleanup_expired_jobs()
    with _jobs_lock:
        job = _jobs.get(job_id)
    if not job:
        raise HTTPException(
            status_code=404,
            detail="Trabajo no encontrado o expirado.",
        )
    return job


allowed_origins_env = os.environ.get("ALLOWED_ORIGINS", "*").strip()
allowed_origins = (
    ["*"]
    if allowed_origins_env == "*"
    else [origin.strip() for origin in allowed_origins_env.split(",") if origin.strip()]
)

app = FastAPI(
    title="YT Playlist MP3 Downloader",
    version=APP_VERSION,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)


@app.get("/api/health")
def health() -> dict[str, object]:
    _cleanup_expired_jobs()
    ffmpeg = check_ffmpeg()
    with _jobs_lock:
        active_jobs = sum(
            1 for job in _jobs.values() if job.status in {"queued", "running"}
        )
    return {
        "status": "ok" if ffmpeg.available else "degraded",
        "version": APP_VERSION,
        "ffmpeg_available": ffmpeg.available,
        "ffmpeg_version": ffmpeg.version_line,
        "yt_dlp_version": yt_dlp.version.__version__,
        "active_jobs": active_jobs,
        "max_active_jobs": MAX_ACTIVE_JOBS,
    }


@app.post("/api/jobs")
def create_job(payload: CreateJobRequest) -> dict[str, object]:
    _cleanup_expired_jobs()
    ffmpeg = check_ffmpeg()
    if not ffmpeg.available:
        raise HTTPException(
            status_code=503,
            detail="FFmpeg no está instalado en el servidor backend.",
        )

    url = _normalize_youtube_url(payload.url)

    with _jobs_lock:
        active_jobs = sum(
            1 for job in _jobs.values() if job.status in {"queued", "running"}
        )
        if active_jobs >= MAX_ACTIVE_JOBS:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"El servidor está procesando {active_jobs} descargas activas. "
                    "Espera un momento e inténtalo de nuevo."
                ),
            )

        job_id = uuid.uuid4().hex[:12]
        output_dir = TEMP_ROOT / job_id
        output_dir.mkdir(parents=True, exist_ok=True)
        job = JobRecord(
            job_id=job_id,
            url=url,
            quality_kbps=payload.quality_kbps,
            max_workers=payload.max_workers,
            output_dir=output_dir,
        )
        _jobs[job_id] = job

    worker = threading.Thread(
        target=_run_job,
        args=(job, ffmpeg.ffmpeg_dir),
        name=f"web-job-{job_id}",
        daemon=True,
    )
    worker.start()
    return job.to_dict()


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, object]:
    job = _get_job_or_404(job_id)
    return job.to_dict()


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict[str, object]:
    job = _get_job_or_404(job_id)
    with job.lock:
        downloader = job.downloader
        if job.status in {"queued", "running"}:
            job.status_text = "Cancelando descargas activas..."
            job.updated_at = time.time()
    if downloader:
        downloader.cancel()
        job.append_log("Cancelación solicitada desde la web.")
    return job.to_dict()


@app.get("/api/jobs/{job_id}/files/{filename:path}")
def download_single_file(job_id: str, filename: str) -> FileResponse:
    job = _get_job_or_404(job_id)
    base_dir = job.output_dir.resolve()
    target = (base_dir / filename).resolve()

    if base_dir not in target.parents or not target.is_file() or target.suffix.lower() != ".mp3":
        raise HTTPException(status_code=404, detail="Archivo MP3 no encontrado.")

    return FileResponse(
        path=target,
        media_type="audio/mpeg",
        filename=target.name,
    )


@app.get("/api/jobs/{job_id}/download")
def download_bundle(
    job_id: str,
    bundle: Literal["auto", "zip"] = Query(default="auto"),
) -> FileResponse:
    job = _get_job_or_404(job_id)
    mp3_paths = sorted(
        (p for p in job.output_dir.glob("*.mp3") if p.is_file()),
        key=lambda p: p.name.lower(),
    )
    if not mp3_paths:
        raise HTTPException(
            status_code=404,
            detail="No hay archivos MP3 disponibles para descargar en este trabajo.",
        )

    if len(mp3_paths) == 1 and bundle == "auto":
        single = mp3_paths[0]
        return FileResponse(
            path=single,
            media_type="audio/mpeg",
            filename=single.name,
        )

    zip_path = TEMP_ROOT / f"yt_playlist_{job.job_id}.zip"
    with job.lock:
        if not zip_path.exists():
            # MP3 files are already compressed, so ZIP_STORED is near-instant.
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
                for mp3_file in mp3_paths:
                    zf.write(mp3_file, arcname=mp3_file.name)
        job.zip_path = zip_path
        job.updated_at = time.time()

    return FileResponse(
        path=zip_path,
        media_type="application/zip",
        filename=f"youtube_mp3_{job.job_id}.zip",
    )


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str) -> dict[str, str]:
    with _jobs_lock:
        job = _jobs.pop(job_id, None)
    if not job:
        raise HTTPException(status_code=404, detail="Trabajo no encontrado.")
    if job.downloader:
        job.downloader.cancel()
    _cleanup_job_files(job)
    return {"status": "deleted", "job_id": job_id}


if DOCS_DIR.is_dir():
    app.mount("/", StaticFiles(directory=DOCS_DIR, html=True), name="frontend")
