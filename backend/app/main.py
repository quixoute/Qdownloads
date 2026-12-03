"""Qdownloads API: authenticated FastAPI + yt-dlp + FFmpeg job service."""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import shutil
import threading
import time
import uuid
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

import yt_dlp
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .security import InvalidURL, safe_filename, validate_url

DOWNLOAD_DIR = Path(os.getenv("DOWNLOAD_DIR", "/downloads"))
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
JOBS_FILE = DOWNLOAD_DIR / "jobs.json"


def _int_env(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}")
    return value


def _float_env(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except ValueError as exc:
        raise RuntimeError(f"{name} must be numeric") from exc
    if not minimum <= value <= maximum:
        raise RuntimeError(f"{name} must be between {minimum} and {maximum}")
    return value


API_KEY = os.getenv("QDOWNLOADS_API_KEY", "").strip()
if len(API_KEY) < 24:
    raise RuntimeError("Set QDOWNLOADS_API_KEY to a random secret of at least 24 characters")
MAX_WORKERS = _int_env("MAX_CONCURRENT_DOWNLOADS", 2, 1, 4)
MAX_QUEUE = _int_env("MAX_QUEUED_JOBS", 10, 1, 100)
MAX_DURATION = _int_env("MAX_DURATION_SECONDS", 7200, 1, 86400)
MAX_FILE_SIZE = _int_env("MAX_FILE_SIZE_MB", 1024, 1, 10240) * 1024 * 1024
RETENTION_HOURS = _float_env("RETENTION_HOURS", 168, 0, 8760)
RATE_LIMIT = _int_env("RATE_LIMIT_PER_MINUTE", 30, 1, 600)
ALLOWED_DOMAINS = [d.strip().lower() for d in os.getenv("ALLOWED_DOMAINS", "").split(",") if d.strip()]
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:8080,http://127.0.0.1:8080").split(",") if o.strip()]
if not CORS_ORIGINS or "*" in CORS_ORIGINS:
    raise RuntimeError("CORS_ORIGINS must contain explicit origins; wildcard CORS is disabled")

MP3_QUALITIES = {"320", "256", "192", "128"}
MP4_QUALITIES = {"best", "2160", "1440", "1080", "720", "480", "360"}
ACTIVE = {"queued", "downloading", "processing"}

app = FastAPI(title="Qdownloads API", version="1.1.0")
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["GET", "POST", "DELETE"],
                   allow_headers=["Authorization", "Content-Type"])
executor = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="qdownloads")
lock = threading.RLock()
save_lock = threading.Lock()
jobs: dict[str, dict] = {}
rate_lock = threading.Lock()
rate_events: dict[str, deque[float]] = defaultdict(deque)


@app.middleware("http")
async def protect_api(request: Request, call_next):
    if request.method == "OPTIONS" or request.url.path == "/api/health":
        return await call_next(request)
    supplied = request.headers.get("authorization", "")
    if (request.url.path.endswith("/events") or request.url.path.endswith("/file")) and not supplied:
        supplied = f"Bearer {request.query_params.get('api_key', '')}"
    expected = f"Bearer {API_KEY}"
    if not hmac.compare_digest(supplied, expected):
        return JSONResponse(status_code=401, content={"detail": "Valid API key required"})
    client = request.client.host if request.client else "unknown"
    now = time.monotonic()
    with rate_lock:
        events = rate_events[client]
        while events and now - events[0] >= 60:
            events.popleft()
        if len(events) >= RATE_LIMIT:
            return JSONResponse(status_code=429, content={"detail": "Rate limit exceeded; retry in a minute"})
        events.append(now)
    return await call_next(request)


def _snapshot() -> dict[str, dict]:
    with lock:
        return {key: dict(value) for key, value in jobs.items()}


def _save() -> None:
    with lock:
        payload = json.dumps(jobs, indent=1)
    tmp = JOBS_FILE.with_suffix(".tmp")
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(JOBS_FILE)


def _load() -> None:
    if not JOBS_FILE.exists():
        return
    try:
        data = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return
        for job in data.values():
            if not isinstance(job, dict) or "status" not in job:
                continue
            if job["status"] in ACTIVE:
                job.update(status="error", error="Interrupted by server restart", finished_at=time.time())
        with lock:
            jobs.update(data)
    except (json.JSONDecodeError, OSError):
        # Preserve the damaged file for manual recovery instead of overwriting it.
        return


_load()


def _public(job: dict) -> dict:
    out = {k: v for k, v in job.items() if k != "filepath"}
    out["download_url"] = f"/api/jobs/{job['id']}/file" if job["status"] == "completed" else None
    return out


def _check(url: str) -> str:
    try:
        return validate_url(url, ALLOWED_DOMAINS or None)
    except InvalidURL as exc:
        raise HTTPException(400, str(exc)) from exc


BASE_OPTS = {"quiet": True, "no_warnings": True, "noplaylist": True, "restrictfilenames": True,
             "socket_timeout": 30, "max_filesize": MAX_FILE_SIZE, "continuedl": False,
             "nopart": True, "cachedir": False}


class InfoRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    url: str = Field(min_length=8, max_length=2048)


class JobRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    url: str = Field(min_length=8, max_length=2048)
    format: Literal["mp3", "mp4"]
    quality: str = Field(default="best", max_length=8)


class CleanupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    older_than_hours: float | None = Field(default=None, ge=0, le=8760)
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
    except yt_dlp.utils.DownloadError as exc:
        raise HTTPException(422, f"Could not read media: {str(exc).replace('ERROR: ', '')[:300]}") from exc
    heights = sorted({f.get("height") for f in data.get("formats") or []
                      if f.get("height") and f.get("vcodec") != "none"}, reverse=True)
    return {"title": data.get("title"), "uploader": data.get("uploader") or data.get("channel"),
            "duration": data.get("duration"), "thumbnail": data.get("thumbnail"),
            "extractor": data.get("extractor_key"), "webpage_url": data.get("webpage_url") or url,
            "heights": heights, "has_video": bool(heights)}


def _mutate(job_id: str, **changes) -> None:
    with lock:
        if job_id in jobs:
            jobs[job_id].update(changes)


def _run(job_id: str) -> None:
    out_dir = DOWNLOAD_DIR / job_id
    try:
        out_dir.mkdir(parents=True, exist_ok=False)

        def hook(data):
            if data["status"] == "downloading":
                total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
                done = data.get("downloaded_bytes") or 0
                if done > MAX_FILE_SIZE:
                    raise yt_dlp.utils.DownloadError("Maximum file size exceeded")
                _mutate(job_id, status="downloading",
                        progress=round(min(done / total * 100, 100), 1) if total else 0,
                        speed=data.get("speed"), eta=data.get("eta"),
                        downloaded_bytes=done, total_bytes=total or None)
            elif data["status"] == "finished":
                _mutate(job_id, status="processing", progress=100, speed=None, eta=None)

        opts = {**BASE_OPTS, "outtmpl": str(out_dir / "%(title).100B.%(ext)s"),
                "progress_hooks": [hook]}
        with lock:
            job = dict(jobs[job_id])
        if job["format"] == "mp3":
            opts.update(format="bestaudio/best", postprocessors=[
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": job["quality"]},
                {"key": "FFmpegMetadata"}])
        else:
            height = job["quality"]
            if height == "best":
                selection = "bv*+ba/b"
            else:
                # Every fallback is constrained to the selected maximum height.
                selection = f"bv*[height<={height}]+ba/b[height<={height}]/b[height<={height}]"
            opts.update(format=selection, merge_output_format="mp4",
                        postprocessors=[{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"},
                                        {"key": "FFmpegMetadata"}])
        opts["match_filter"] = yt_dlp.utils.match_filter_func(f"duration <= {MAX_DURATION}")
        _mutate(job_id, status="downloading")
        with yt_dlp.YoutubeDL(opts) as ydl:
            data = ydl.extract_info(job["url"], download=True)
        title = data.get("title") or job.get("title")
        files = [p for p in out_dir.iterdir() if p.is_file() and p.suffix.lower() == f".{job['format']}"]
        if not files:
            raise RuntimeError("No output file produced; check media availability and FFmpeg")
        src = max(files, key=lambda path: path.stat().st_size)
        if src.stat().st_size > MAX_FILE_SIZE:
            raise RuntimeError("Maximum file size exceeded")
        final = out_dir / f"{safe_filename(title or src.stem)}.{job['format']}"
        if src != final:
            src.rename(final)
        for path in out_dir.iterdir():
            if path != final and path.is_file():
                path.unlink(missing_ok=True)
        _mutate(job_id, status="completed", progress=100, title=title, filename=final.name,
                filepath=str(final), size=final.stat().st_size, speed=None, eta=None, finished_at=time.time())
    except Exception as exc:  # noqa: BLE001
        shutil.rmtree(out_dir, ignore_errors=True)
        _mutate(job_id, status="error", error=str(exc).replace("ERROR: ", "")[:300],
                speed=None, eta=None, finished_at=time.time())
    finally:
        _save()


@app.post("/api/jobs", status_code=201)
def create_job(req: JobRequest):
    url = _check(req.url)
    allowed = MP3_QUALITIES if req.format == "mp3" else MP4_QUALITIES
    quality = req.quality if req.quality in allowed else ("192" if req.format == "mp3" else "best")
    with lock:
        active = sum(1 for job in jobs.values() if job["status"] in ACTIVE)
        if active >= MAX_WORKERS + MAX_QUEUE:
            raise HTTPException(429, "Download queue is full; wait for an existing job to finish")
        job_id = uuid.uuid4().hex
        jobs[job_id] = {"id": job_id, "url": url, "format": req.format, "quality": quality,
                        "status": "queued", "progress": 0, "title": None, "filename": None,
                        "size": None, "speed": None, "eta": None, "downloaded_bytes": 0,
                        "total_bytes": None, "error": None, "created_at": time.time(),
                        "finished_at": None, "filepath": None}
        response = _public(dict(jobs[job_id]))
    _save()
    try:
        executor.submit(_run, job_id)
    except RuntimeError as exc:
        _mutate(job_id, status="error", error="Download worker is unavailable", finished_at=time.time())
        _save()
        raise HTTPException(503, "Download worker is unavailable") from exc
    return response


@app.get("/api/jobs")
def list_jobs():
    return sorted((_public(job) for job in _snapshot().values()),
                  key=lambda job: job["created_at"], reverse=True)


def _get(job_id: str) -> dict:
    with lock:
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(404, "Job not found")
        return dict(job)


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    return _public(_get(job_id))


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str):
    _get(job_id)

    async def stream():
        last = None
        while True:
            try:
                job = _get(job_id)
            except HTTPException:
                break
            payload = json.dumps(_public(job))
            if payload != last:
                yield f"data: {payload}\\n\\n"
                last = payload
            if job["status"] not in ACTIVE:
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})


@app.get("/api/jobs/{job_id}/file")
def job_file(job_id: str):
    job = _get(job_id)
    if job["status"] != "completed" or not job.get("filepath"):
        raise HTTPException(409, "File not ready")
    path = Path(job["filepath"]).resolve()
    if DOWNLOAD_DIR.resolve() not in path.parents or not path.is_file():
        raise HTTPException(410, "File no longer available")
    media = "audio/mpeg" if job["format"] == "mp3" else "video/mp4"
    return FileResponse(path, media_type=media, filename=job["filename"])


def _delete(job_id: str) -> None:
    with lock:
        jobs.pop(job_id, None)
    shutil.rmtree(DOWNLOAD_DIR / job_id, ignore_errors=True)


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    job = _get(job_id)
    if job["status"] in ACTIVE:
        raise HTTPException(409, "Job is still running")
    _delete(job_id)
    _save()
    return {"deleted": job_id}


@app.post("/api/cleanup")
def cleanup(req: CleanupRequest):
    now = time.time()
    removed = []
    with lock:
        candidates = [(jid, dict(job)) for jid, job in jobs.items()]
    for jid, job in candidates:
        if job["status"] in ACTIVE or (job["status"] == "error" and not req.include_failed):
            continue
        age = now - (job.get("finished_at") or job["created_at"])
        if req.older_than_hours is not None and age < req.older_than_hours * 3600:
            continue
        _delete(jid)
        removed.append(jid)
    _save()
    return {"removed": removed, "count": len(removed)}


@app.get("/api/stats")
def stats():
    total = sum(path.stat().st_size for path in DOWNLOAD_DIR.rglob("*") if path.is_file())
    with lock:
        count = len(jobs)
    return {"jobs": count, "disk_bytes": total, "retention_hours": RETENTION_HOURS or None}


async def _retention_loop():
    while True:
        await asyncio.sleep(600)
        if RETENTION_HOURS:
            cleanup(CleanupRequest(older_than_hours=RETENTION_HOURS))


@app.on_event("startup")
async def _startup():
    asyncio.create_task(_retention_loop())
