"""LinkGrab backend: turns pasted links into MP4 / MP3 files using yt-dlp + ffmpeg.

Run from the project root:
    python backend/main.py
or:
    python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import ipaddress
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import yt_dlp
from yt_dlp.version import __version__ as YTDLP_VERSION
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"
FRONTEND_INDEX = FRONTEND_DIR / "index.html"
JOBS_ROOT = Path(tempfile.gettempdir()) / "linkgrab_jobs"

JOB_TTL_SECONDS = 2 * 60 * 60  # files are kept for 2 hours after the job finishes
MAX_URLS = 25
MAX_URL_LENGTH = 2048


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.getenv(name, str(default))))
    except ValueError:
        return default


# Abuse protection. All limits can be tuned from hosting environment variables.
RATE_LIMIT_JOBS = _env_int("RATE_LIMIT_JOBS", 10)  # new jobs allowed per IP ...
RATE_LIMIT_WINDOW = _env_int("RATE_LIMIT_WINDOW_SECONDS", 600)  # ... in this many seconds
MAX_ACTIVE_JOBS_PER_IP = _env_int("MAX_ACTIVE_JOBS_PER_IP", 2)
MAX_ACTIVE_JOBS = _env_int("MAX_ACTIVE_JOBS", 6)
MAX_JOB_BODY_BYTES = _env_int("MAX_JOB_BODY_BYTES", 64 * 1024)
# Set TRUST_PROXY=1 on Render/Railway/Fly/behind nginx so rate limits use the
# real client IP from X-Forwarded-For instead of the proxy's IP.
TRUST_PROXY = os.getenv("TRUST_PROXY", "").strip().lower() in ("1", "true", "yes")
_DOCS_ENABLED = os.getenv("ENABLE_DOCS", "").strip().lower() in ("1", "true", "yes")

ALLOWED_QUALITY: dict[str, set[str]] = {
    "mp4": {"best", "1080", "720", "480", "360"},
    "mp3": {"320", "192", "128"},
}
DEFAULT_QUALITY = {"mp4": "best", "mp3": "192"}

VIDEO_EXTS_TO_REMUX = {".webm", ".mkv", ".flv", ".ts", ".mov", ".avi"}
PARTIAL_SUFFIXES = (".part", ".ytdl", ".temp", ".tmp")

# Hide console windows when calling ffmpeg on Windows (no-op elsewhere).
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # A restart invalidates old jobs, so start with a clean temp folder.
    JOBS_ROOT.mkdir(parents=True, exist_ok=True)
    for child in JOBS_ROOT.iterdir():
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
    yield


app = FastAPI(
    title="LinkGrab",
    lifespan=lifespan,
    # API docs are handy locally but unnecessary attack surface in production.
    docs_url="/docs" if _DOCS_ENABLED else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _DOCS_ENABLED else None,
)

# CORS: "*" is convenient for local testing. In production set ALLOWED_ORIGINS
# to your frontend URL, e.g. ALLOWED_ORIGINS=https://my-app.vercel.app.
# For Vercel preview URLs you can additionally set a regex such as
# ALLOWED_ORIGIN_REGEX=^https://my-app-.*\.vercel\.app$
_origins_env = os.getenv("ALLOWED_ORIGINS", "*").strip()
_allowed_origins = ["*"] if _origins_env == "*" else [o.strip() for o in _origins_env.split(",") if o.strip()]
_allowed_origin_regex = os.getenv("ALLOWED_ORIGIN_REGEX", "").strip() or None
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_origin_regex=_allowed_origin_regex,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type"],
)


@app.middleware("http")
async def guard_requests(request: Request, call_next):
    """Reject oversized request bodies and add a couple of safe default headers."""
    if request.method == "POST":
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > MAX_JOB_BODY_BYTES:
            return JSONResponse(status_code=413, content={"detail": "Request body is too large."})
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


# --------------------------------------------------------------------------- #
# Job storage
# --------------------------------------------------------------------------- #
class Job:
    def __init__(self, job_id: str, fmt: str, quality: str, urls: list[str], client_ip: str = "") -> None:
        self.id = job_id
        self.format = fmt
        self.quality = quality
        self.urls = urls
        self.client_ip = client_ip
        self.dir = JOBS_ROOT / job_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.status = "queued"  # queued -> running -> done
        self.error: str | None = None
        self.created_at = time.time()
        self.lock = threading.Lock()
        self.items: list[dict[str, Any]] = [
            {
                "index": i,
                "url": u,
                "status": "pending",  # pending -> downloading -> processing -> done | error
                "title": None,
                "progress": 0.0,
                "error": None,
                "filename": None,
            }
            for i, u in enumerate(urls)
        ]

    def update_item(self, index: int, **fields: Any) -> None:
        with self.lock:
            self.items[index].update(fields)

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            items = [dict(it) for it in self.items]
            status = self.status
        done = sum(1 for it in items if it["status"] == "done")
        failed = sum(1 for it in items if it["status"] == "error")
        finished = all(it["status"] in ("done", "error") for it in items)
        return {
            "job_id": self.id,
            "status": status,
            "format": self.format,
            "quality": self.quality,
            "items": items,
            "done": done,
            "failed": failed,
            "total": len(items),
            "zip_ready": done > 0 and finished,
        }


JOBS: dict[str, Job] = {}
JOBS_LOCK = threading.Lock()

# Sliding-window job quota per client IP: {ip: deque[timestamps]}.
_ATTEMPTS: dict[str, deque[float]] = {}
_ATTEMPTS_LOCK = threading.Lock()


def _client_ip(request: Request) -> str:
    """Best-effort client IP. Only trusts proxy headers when TRUST_PROXY=1.

    When behind a single reverse proxy (Render/Railway/Fly), the right-most
    X-Forwarded-For entry is the address the proxy saw; earlier entries could be
    spoofed by the caller.
    """
    if TRUST_PROXY:
        forwarded = request.headers.get("x-forwarded-for", "")
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1]
        real_ip = request.headers.get("x-real-ip", "").strip()
        if real_ip:
            return real_ip
    return request.client.host if request.client else "unknown"


def _check_rate_limit(ip: str) -> int | None:
    """Return seconds to wait if the IP has used up its quota, otherwise None."""
    now = time.time()
    cutoff = now - RATE_LIMIT_WINDOW
    with _ATTEMPTS_LOCK:
        # Drop empty/expired buckets so the dict can't grow without bound.
        for key in [k for k, q in _ATTEMPTS.items() if not q or q[-1] <= cutoff]:
            _ATTEMPTS.pop(key, None)
        q = _ATTEMPTS.get(ip)
        if q is not None:
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= RATE_LIMIT_JOBS:
                return max(1, int(q[0] + RATE_LIMIT_WINDOW - now) + 1)
    return None


def _record_job_attempt(ip: str) -> None:
    now = time.time()
    with _ATTEMPTS_LOCK:
        _ATTEMPTS.setdefault(ip, deque()).append(now)


def cleanup_old_jobs() -> None:
    """Remove jobs older than JOB_TTL_SECONDS plus orphaned folders."""
    now = time.time()
    with JOBS_LOCK:
        expired = [
            jid
            for jid, job in JOBS.items()
            if now - job.created_at > JOB_TTL_SECONDS and job.status != "running"
        ]
        for jid in expired:
            JOBS.pop(jid, None)
    for jid in expired:
        shutil.rmtree(JOBS_ROOT / jid, ignore_errors=True)

    if JOBS_ROOT.exists():
        with JOBS_LOCK:
            active = set(JOBS.keys())
        for child in JOBS_ROOT.iterdir():
            if child.is_dir() and child.name not in active:
                try:
                    if now - child.stat().st_mtime > 120:
                        shutil.rmtree(child, ignore_errors=True)
                except OSError:
                    pass


def _get_job(job_id: str) -> Job:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found (it may have expired).")
    return job


# --------------------------------------------------------------------------- #
# URL validation (basic SSRF guard: only public http/https URLs)
# --------------------------------------------------------------------------- #
def _is_public_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    try:
        infos = socket.getaddrinfo(parsed.hostname, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        # Unresolvable host: let yt-dlp produce the real error message later.
        return True
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return False
    return True


# --------------------------------------------------------------------------- #
# yt-dlp helpers
# --------------------------------------------------------------------------- #
class _QuietLogger:
    def debug(self, msg: str) -> None: ...
    def info(self, msg: str) -> None: ...
    def warning(self, msg: str) -> None: ...
    def warn(self, msg: str) -> None: ...
    def error(self, msg: str) -> None: ...


def _mp4_selector(quality: str) -> str:
    if quality == "best":
        return "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best[ext=mp4]/best"
    h = int(quality)
    return (
        f"bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={h}]+bestaudio/"
        f"best[height<={h}][ext=mp4]/best[height<={h}]/best"
    )


def _mp4_single_selector(quality: str) -> str:
    if quality == "best":
        return "best[ext=mp4]/best"
    h = int(quality)
    return f"best[height<={h}][ext=mp4]/best[height<={h}]/best"


def _find_output(job_dir: Path, prefix: str) -> Path | None:
    best: Path | None = None
    for p in job_dir.iterdir():
        if not p.is_file() or not p.name.startswith(prefix):
            continue
        if p.name.lower().endswith(PARTIAL_SUFFIXES) or ".temp." in p.name.lower():
            continue
        try:
            if p.stat().st_size <= 0:
                continue
        except OSError:
            continue
        if best is None or p.stat().st_mtime > best.stat().st_mtime:
            best = p
    return best


def _remux_to_mp4(path: Path) -> Path:
    """Turn webm/mkv/etc. into a real .mp4 without re-encoding (when possible)."""
    if path.suffix.lower() not in VIDEO_EXTS_TO_REMUX:
        return path
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return path
    target = path.with_suffix(".mp4")
    cmd = [
        ffmpeg, "-y", "-loglevel", "error",
        "-i", str(path),
        "-c", "copy", "-movflags", "+faststart",
        str(target),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=600, creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return path
    if result.returncode == 0 and target.is_file() and target.stat().st_size > 0:
        path.unlink(missing_ok=True)
        return target
    target.unlink(missing_ok=True)
    return path


def _title_from_filename(filename: str, fallback_url: str) -> str:
    stem = Path(filename).stem
    stem = re.sub(r"^\d+_", "", stem)
    stem = re.sub(r"\s*\[[^\]]+\]$", "", stem).strip()
    return stem or fallback_url


def _download_one(job: Job, index: int, url: str) -> Path:
    prefix = f"{index:02d}_"
    outtmpl = str(job.dir / (prefix + "%(title).100s [%(id)s].%(ext)s"))
    has_ffmpeg = shutil.which("ffmpeg") is not None

    def progress_hook(d: dict[str, Any]) -> None:
        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            got = d.get("downloaded_bytes") or 0
            pct = min(99.0, got / total * 100.0) if total else 0.0
            with job.lock:
                item = job.items[index]
                item["status"] = "downloading"
                if pct > item["progress"]:
                    item["progress"] = round(pct, 1)
        elif status == "finished":
            job.update_item(index, status="processing", progress=99.0)

    def postprocessor_hook(d: dict[str, Any]) -> None:
        if d.get("status") == "started":
            job.update_item(index, status="processing", progress=99.0)

    opts: dict[str, Any] = {
        "outtmpl": outtmpl,
        "noplaylist": True,
        "playlist_items": "1",
        "windowsfilenames": True,
        "trim_file_name": 160,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "retries": 3,
        "fragment_retries": 3,
        "socket_timeout": 30,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        "logger": _QuietLogger(),
    }

    if job.format == "mp3":
        if not has_ffmpeg:
            raise RuntimeError("ffmpeg is not installed or not on PATH (it is needed to make MP3 files).")
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": job.quality},
            {"key": "FFmpegMetadata"},
        ]
    else:
        opts["format"] = _mp4_selector(job.quality) if has_ffmpeg else _mp4_single_selector(job.quality)
        if has_ffmpeg:
            opts["merge_output_format"] = "mp4"

    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.extract_info(url, download=True)

    path = _find_output(job.dir, prefix)
    if path is None:
        raise RuntimeError("Download finished but the output file could not be found.")
    if job.format == "mp4":
        path = _remux_to_mp4(path)
    return path


def _run_job(job: Job) -> None:
    with job.lock:
        job.status = "running"
    for item in job.items:
        idx = item["index"]
        url = item["url"]
        job.update_item(idx, status="downloading", progress=0.0, error=None)
        try:
            path = _download_one(job, idx, url)
            job.update_item(
                idx,
                status="done",
                progress=100.0,
                title=_title_from_filename(path.name, url),
                filename=path.name,
                error=None,
            )
        except Exception as exc:  # noqa: BLE001 - surface any downloader error to the UI
            msg = re.sub(r"\x1b\[[0-9;]*m", "", str(exc)).strip() or exc.__class__.__name__
            if len(msg) > 500:
                msg = msg[:500] + "..."
            job.update_item(idx, status="error", progress=100.0, error=msg)
    with job.lock:
        job.status = "done"


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #
class JobRequest(BaseModel):
    urls: list[str]
    format: Literal["mp4", "mp3"] = "mp4"
    quality: str = "best"


def _safe_name(name: str, fallback: str = "download") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return cleaned[:120] or fallback


@app.get("/")
def index() -> FileResponse:
    if not FRONTEND_INDEX.exists():
        raise HTTPException(status_code=500, detail="frontend/index.html not found.")
    return FileResponse(FRONTEND_INDEX)


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "yt_dlp": YTDLP_VERSION,
    }


@app.post("/api/jobs")
def create_job(req: JobRequest, request: Request) -> dict[str, str]:
    urls: list[str] = []
    for raw in req.urls:
        u = raw.strip()
        if not u:
            continue
        if len(u) > MAX_URL_LENGTH:
            raise HTTPException(status_code=400, detail="One of the links is too long.")
        if u not in urls:
            urls.append(u)

    if not urls:
        raise HTTPException(status_code=400, detail="Paste at least one link.")
    if len(urls) > MAX_URLS:
        raise HTTPException(status_code=400, detail=f"Too many links (max {MAX_URLS} per job).")

    for u in urls:
        if not _is_public_url(u):
            raise HTTPException(status_code=400, detail=f"Invalid or unsupported link: {u}")

    quality = req.quality if req.quality in ALLOWED_QUALITY[req.format] else DEFAULT_QUALITY[req.format]

    cleanup_old_jobs()
    ip = _client_ip(request)

    # Limits are checked and the job is registered atomically so parallel
    # requests can't sneak past the quotas.
    with JOBS_LOCK:
        active_jobs = [j for j in JOBS.values() if j.status in ("queued", "running")]
        if sum(1 for j in active_jobs if j.client_ip == ip) >= MAX_ACTIVE_JOBS_PER_IP:
            raise HTTPException(
                status_code=429,
                detail="You already have downloads running. Wait for them to finish before starting another job.",
                headers={"Retry-After": "30"},
            )
        if len(active_jobs) >= MAX_ACTIVE_JOBS:
            raise HTTPException(
                status_code=429,
                detail="The server is busy with other downloads. Please try again in a minute.",
                headers={"Retry-After": "60"},
            )
        retry_after = _check_rate_limit(ip)
        if retry_after is not None:
            raise HTTPException(
                status_code=429,
                detail=f"Too many download jobs from your network. Please wait about {retry_after} seconds and try again.",
                headers={"Retry-After": str(retry_after)},
            )
        _record_job_attempt(ip)
        job = Job(uuid.uuid4().hex[:12], req.format, quality, urls, client_ip=ip)
        JOBS[job.id] = job

    threading.Thread(target=_run_job, args=(job,), daemon=True).start()
    return {"job_id": job.id}


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    return _get_job(job_id).snapshot()


@app.get("/api/jobs/{job_id}/files/{index}")
def get_file(job_id: str, index: int) -> FileResponse:
    job = _get_job(job_id)
    with job.lock:
        if index < 0 or index >= len(job.items):
            raise HTTPException(status_code=404, detail="No such file.")
        item = dict(job.items[index])
    if item["status"] != "done" or not item["filename"]:
        raise HTTPException(status_code=404, detail="File is not ready.")
    path = job.dir / item["filename"]
    if not path.is_file():
        raise HTTPException(status_code=404, detail="File no longer exists.")
    base = _safe_name(item["title"] or f"download-{index + 1}")
    return FileResponse(path, filename=f"{base}{path.suffix}")


@app.get("/api/jobs/{job_id}/zip")
def get_zip(job_id: str) -> FileResponse:
    job = _get_job(job_id)
    zip_path = job.dir / "_downloads.zip"
    with job.lock:
        pending = [it for it in job.items if it["status"] in ("pending", "downloading", "processing")]
        if pending:
            raise HTTPException(status_code=409, detail="Job is still running. Wait for it to finish.")
        if not zip_path.exists():
            done_items = [
                (it["index"], it["title"], it["filename"])
                for it in job.items
                if it["status"] == "done" and it["filename"]
            ]
            if not done_items:
                raise HTTPException(status_code=400, detail="Nothing was downloaded successfully.")
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
                used: set[str] = set()
                for idx, title, filename in done_items:
                    p = job.dir / filename
                    if not p.is_file():
                        continue
                    base = _safe_name(title or f"download-{idx + 1}")
                    arc = f"{idx + 1:02d}_{base}{p.suffix}"
                    n = 2
                    while arc.lower() in used:
                        arc = f"{idx + 1:02d}_{base} ({n}){p.suffix}"
                        n += 1
                    used.add(arc.lower())
                    zf.write(p, arcname=arc)
    if not zip_path.exists():
        raise HTTPException(status_code=400, detail="Nothing was downloaded successfully.")
    return FileResponse(
        zip_path,
        filename=f"linkgrab-{job_id[:6]}.zip",
        media_type="application/zip",
    )


# --------------------------------------------------------------------------- #
# SEO / static assets (robots.txt, sitemap.xml, favicons, social image)
# --------------------------------------------------------------------------- #
@app.get("/robots.txt", include_in_schema=False)
def robots_txt() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "robots.txt", media_type="text/plain")


@app.get("/sitemap.xml", include_in_schema=False)
def sitemap_xml() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "sitemap.xml", media_type="application/xml")


@app.get("/favicon.ico", include_in_schema=False)
def favicon_ico() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "assets" / "favicon.ico", media_type="image/x-icon")


app.mount("/assets", StaticFiles(directory=FRONTEND_DIR / "assets"), name="assets")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
    )
