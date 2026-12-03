"""Qdownloads API: FastAPI + yt-dlp + FFmpeg with async jobs."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

import yt_dlp
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from .security import InvalidURL, safe_filename, validate_url

DOWNLOAD_DIR = Path(os.getenv("DOWNLOAD_DIR", "/downloads"))
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
JOBS_FILE = DOWNLOAD_DIR / "jobs.json"
MAX_WORKERS = int(os.getenv("MAX_CONCURRENT_DOWNLOADS", "2"))
MAX_DURATION = int(os.getenv("MAX_DURATION_SECONDS", "0"))  # 0 = unlimited
RETENTION_HOURS = float(os.getenv("RETENTION_HOURS", "0"))  # 0 = keep forever
ALLOWED_DOMAINS = [d.strip().lower() for d in os.getenv("ALLOWED_DOMAINS", "").split(",") if d.strip()]
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()]

MP3_QUALITIES = {"320", "256", "192", "128"}
MP4_QUALITIES = {"best", "2160", "1440", "1080", "720", "480", "360"}

app = FastAPI(title="Qdownloads API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

executor = ThreadPoolExecutor(max_workers=MAX_WORKERS)
lock = threading.Lock()
jobs: dict[str, dict] = {}


def _save() -> None:
    with lock:
        tmp = JOBS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(jobs, indent=1))
        tmp.replace(JOBS_FILE)


def _load() -> None:
    if JOBS_FILE.exists():
        try:
            data = json.loads(JOBS_FILE.read_text())
        except json.JSONDecodeError:
            return
        for j in data.values():
            if j["status"] in ("queued", "downloading", "processing"):
                j["status"] = "error"
                j["error"] = "Interrupted by server restart"
        jobs.update(data)


_load()


def _public(job: dict) -> dict:
    out = {k: v for k, v in job.items() if k != "filepath"}
    out["download_url"] = f"/api/jobs/{job['id']}/file" if job["status"] == "completed" else None
    return out


def _check(url: str) -> str:
    try:
        return validate_url(url, ALLOWED_DOMAINS or None)
    except InvalidURL as e:
        raise HTTPException(400, str(e))


BASE_OPTS = {
    "quiet": True,
    "no_warnings": True,
    "noplaylist": True,
    "restrictfilenames": True,
    "socket_timeout": 30,
}


class InfoRequest(BaseModel):
    url: str


class JobRequest(BaseModel):
    url: str
    format: Literal["mp3", "mp4"]
    quality: str = Field(default="best")


class CleanupRequest(BaseModel):
    older_than_hours: float | None = None
    include_failed: bool = True


@app.get("/api/health")
def health():
    return {"ok": True, "ffmpeg": shutil.which("ffmpeg") is not None, "yt_dlp": yt_dlp.version.__version__}


@app.post("/api/info")
async def info(req: InfoRequest):
    url = _check(req.url)

    def extract():
        with yt_dlp.YoutubeDL({**BASE_OPTS, "skip_download": True}) as ydl:
            return ydl.extract_info(url, download=False)

    try:
        data = await asyncio.get_running_loop().run_in_executor(None, extract)
    except yt_dlp.utils.DownloadError as e:
        raise HTTPException(422, f"Could not read media: {str(e).replace('ERROR: ', '')[:300]}")
    heights = sorted({f.get("height") for f in data.get("formats") or [] if f.get("height") and f.get("vcodec") != "none"}, reverse=True)
    return {
        "title": data.get("title"),
        "uploader": data.get("uploader") or data.get("channel"),
        "duration": data.get("duration"),
        "thumbnail": data.get("thumbnail"),
        "extractor": data.get("extractor_key"),
        "webpage_url": data.get("webpage_url") or url,
        "heights": heights,
        "has_video": bool(heights),
    }


def _run(job_id: str) -> None:
    job = jobs[job_id]
    out_dir = DOWNLOAD_DIR / job_id
    out_dir.mkdir(parents=True, exist_ok=True)

    def hook(d):
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            job.update(
                status="downloading",
                progress=round(done / total * 100, 1) if total else job["progress"],
                speed=d.get("speed"),
                eta=d.get("eta"),
                downloaded_bytes=done,
                total_bytes=total or None,
            )
        elif d["status"] == "finished":
            job.update(status="processing", progress=100, speed=None, eta=None)

    def pp_hook(d):
        if d["status"] == "started":
            job["status"] = "processing"

    opts = {
        **BASE_OPTS,
        "outtmpl": str(out_dir / "%(title).100B.%(ext)s"),
        "progress_hooks": [hook],
        "postprocessor_hooks": [pp_hook],
    }
    if job["format"] == "mp3":
        opts.update(
            format="bestaudio/best",
            postprocessors=[{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": job["quality"]},
                            {"key": "FFmpegMetadata"}],
        )
    else:
        h = job["quality"]
        sel = "bv*+ba/b" if h == "best" else f"bv*[height<={h}]+ba/b[height<={h}]/b"
        opts.update(format=sel, merge_output_format="mp4",
                    postprocessors=[{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}, {"key": "FFmpegMetadata"}])
    if MAX_DURATION:
        opts["match_filter"] = yt_dlp.utils.match_filter_func(f"duration <= {MAX_DURATION}")

    try:
        job["status"] = "downloading"
        with yt_dlp.YoutubeDL(opts) as ydl:
            data = ydl.extract_info(job["url"], download=True)
            job["title"] = data.get("title") or job.get("title")
        files = [p for p in out_dir.iterdir() if p.is_file() and p.suffix.lower() == f".{job['format']}"]
        if not files:
            raise RuntimeError("No output file produced (the media may exceed the server's limits)")
        src = max(files, key=lambda p: p.stat().st_size)
        final = out_dir / f"{safe_filename(job.get('title') or src.stem)}.{job['format']}"
        if src != final:
            src.rename(final)
        for p in out_dir.iterdir():
            if p != final and p.is_file():
                p.unlink(missing_ok=True)
        job.update(status="completed", progress=100, filename=final.name, filepath=str(final),
                   size=final.stat().st_size, finished_at=time.time())
    except Exception as e:  # noqa: BLE001
        msg = str(e).replace("ERROR: ", "")[:300]
        job.update(status="error", error=msg, finished_at=time.time())
    finally:
        _save()


@app.post("/api/jobs", status_code=201)
def create_job(req: JobRequest):
    url = _check(req.url)
    allowed = MP3_QUALITIES if req.format == "mp3" else MP4_QUALITIES
    quality = req.quality if req.quality in allowed else ("192" if req.format == "mp3" else "best")
    job_id = uuid.uuid4().hex[:12]
    jobs[job_id] = {
        "id": job_id, "url": url, "format": req.format, "quality": quality,
        "status": "queued", "progress": 0, "title": None, "filename": None, "size": None,
        "speed": None, "eta": None, "downloaded_bytes": 0, "total_bytes": None,
        "error": None, "created_at": time.time(), "finished_at": None, "filepath": None,
    }
    _save()
    executor.submit(_run, job_id)
    return _public(jobs[job_id])


@app.get("/api/jobs")
def list_jobs():
    return sorted((_public(j) for j in jobs.values()), key=lambda j: j["created_at"], reverse=True)


def _get(job_id: str) -> dict:
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return job


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return _public(_get(job_id))


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str):
    _get(job_id)

    async def stream():
        last = None
        while True:
            job = jobs.get(job_id)
            if not job:
                break
            payload = json.dumps(_public(job))
            if payload != last:
                yield f"data: {payload}\n\n"
                last = payload
            if job["status"] in ("completed", "error"):
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/jobs/{job_id}/file")
def job_file(job_id: str):
    job = _get(job_id)
    if job["status"] != "completed" or not job.get("filepath"):
        raise HTTPException(409, "File not ready")
    path = Path(job["filepath"]).resolve()
    if DOWNLOAD_DIR.resolve() not in path.parents or not path.exists():
        raise HTTPException(410, "File no longer available")
    media = "audio/mpeg" if job["format"] == "mp3" else "video/mp4"
    return FileResponse(path, media_type=media, filename=job["filename"])


def _delete(job_id: str) -> None:
    shutil.rmtree(DOWNLOAD_DIR / job_id, ignore_errors=True)
    jobs.pop(job_id, None)


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    job = _get(job_id)
    if job["status"] in ("queued", "downloading", "processing"):
        raise HTTPException(409, "Job is still running")
    _delete(job_id)
    _save()
    return {"deleted": job_id}


@app.post("/api/cleanup")
def cleanup(req: CleanupRequest):
    now = time.time()
    removed = []
    for jid, j in list(jobs.items()):
        if j["status"] in ("queued", "downloading", "processing"):
            continue
        if j["status"] == "error" and not req.include_failed:
            continue
        if req.older_than_hours is not None and now - (j.get("finished_at") or j["created_at"]) < req.older_than_hours * 3600:
            continue
        _delete(jid)
        removed.append(jid)
    _save()
    return {"removed": removed, "count": len(removed)}


@app.get("/api/stats")
def stats():
    total = sum(p.stat().st_size for p in DOWNLOAD_DIR.rglob("*") if p.is_file())
    return {"jobs": len(jobs), "disk_bytes": total, "retention_hours": RETENTION_HOURS or None}


async def _retention_loop():
    while True:
        await asyncio.sleep(600)
        if RETENTION_HOURS:
            cleanup(CleanupRequest(older_than_hours=RETENTION_HOURS))


@app.on_event("startup")
async def _startup():
    asyncio.create_task(_retention_loop())