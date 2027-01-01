"""
Backend SimpanAja: FastAPI + yt-dlp + ffmpeg.

Terbuka untuk umum tanpa akun; dijaga dengan batas unduhan per alamat IP.

Endpoint:
  GET  /health    cek server dan ffmpeg
  POST /download  {"url": "...", "quality": "auto" | "720" | "480"} -> file MP4

Variabel lingkungan (semuanya opsional):
  ALLOWED_ORIGINS   daftar origin frontend, dipisah koma
  MAX_FILESIZE_MB   batas ukuran unduhan (bawaan 500)
  MAX_DURATION_MIN  batas durasi video (bawaan 60)
  JOB_TIMEOUT_SEC   batas waktu unduhan per video (bawaan 600)
  MAX_CONCURRENT    jumlah unduhan bersamaan (bawaan 2)
  MAX_PER_HOUR      batas unduhan per alamat IP per jam (bawaan 30)
  COOKIES_FILE      path cookies.txt (format Netscape) untuk video yang butuh login
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
import threading
import time
from collections import deque
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs, quote, urlsplit

import yt_dlp
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from yt_dlp.networking import HEADRequest

log = logging.getLogger("simpanaja")

# --------------------------------------------------------------------------
# Konfigurasi
# --------------------------------------------------------------------------
ALLOWED_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in os.getenv(
        "ALLOWED_ORIGINS",
        "https://rimatsaniyah.github.io,http://localhost:8080,http://127.0.0.1:8080",
    ).split(",")
    if origin.strip()
]
MAX_FILESIZE_MB = int(os.getenv("MAX_FILESIZE_MB", "500"))
MAX_DURATION_MIN = int(os.getenv("MAX_DURATION_MIN", "60"))
JOB_TIMEOUT_SEC = int(os.getenv("JOB_TIMEOUT_SEC", "600"))
MAX_CONCURRENT = int(os.getenv("MAX_CONCURRENT", "2"))
MAX_PER_HOUR = int(os.getenv("MAX_PER_HOUR", "30"))
COOKIES_FILE = os.getenv("COOKIES_FILE", "").strip()

# Setiap unduhan memakai sub-folder sendiri di sini, lalu dihapus.
WORK_ROOT = Path(tempfile.gettempdir()) / "simpanaja"
STALE_AFTER_SEC = JOB_TIMEOUT_SEC + 3600

# Hanya extractor ini yang boleh dipakai yt-dlp, termasuk setelah redirect dari
# link pendek. Jadi server tidak bisa disuruh membuka alamat sembarangan.
ALLOWED_EXTRACTORS = [r"youtube.*", r"instagram.*", r".*tiktok.*"]

# MP4 + M4A dulu (paling cocok untuk HP), baru format lain sebagai cadangan.
FORMAT = (
    "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
    "/bestvideo+bestaudio/bestvideo"
)
# Dipakai lewat format_sort, bukan filter [height<=...], karena "res" menghitung
# sisi terpendek. Video tegak (Shorts/Reels 1080x1920) jadi tetap benar.
QUALITY_RES = {"auto": 1080, "720": 720, "480": 480}

slots = threading.BoundedSemaphore(MAX_CONCURRENT)

app = FastAPI(title="SimpanAja API", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
    expose_headers=["Content-Disposition", "Content-Length", "X-Video-Title"],
    max_age=3600,
)


class DownloadRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    quality: Literal["auto", "720", "480"] = "auto"


class JobError(Exception):
    """Kegagalan yang pesannya aman dan ramah untuk ditampilkan ke pengguna."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.message = message
        self.status = status


# --------------------------------------------------------------------------
# Pemeriksaan
# --------------------------------------------------------------------------
recent: dict[str, deque[float]] = {}  # alamat IP -> waktu unduhan dalam satu jam terakhir
recent_lock = threading.Lock()


def client_ip(request: Request) -> str:
    """IP pengunjung. Hosting menaruhnya di awal X-Forwarded-For.

    Header ini bisa dipalsukan, jadi hanya dipakai untuk membagi jatah secara adil;
    beban server tetap dibatasi oleh MAX_CONCURRENT.
    """
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return forwarded[:64] or (request.client.host if request.client else "?")


def check_quota(ip: str) -> None:
    now = time.monotonic()
    with recent_lock:
        for key, times in list(recent.items()):
            while times and times[0] < now - 3600:
                times.popleft()
            if not times:
                del recent[key]
        times = recent.setdefault(ip, deque())
        if len(times) >= MAX_PER_HOUR:
            raise JobError("Sudah banyak video yang disimpan. Istirahat dulu, coba lagi satu jam lagi ya ☕", 429)
        times.append(now)


def check_url(raw: str) -> str:
    """Pastikan link menuju SATU video di platform yang didukung."""
    try:
        parts = urlsplit(raw.strip())
        host = (parts.hostname or "").lower()
    except ValueError:
        raise JobError("Link-nya belum benar. Coba salin ulang dari aplikasinya ya 🙏", 400)

    if parts.scheme not in ("http", "https"):
        raise JobError("Link-nya belum benar. Coba salin ulang dari aplikasinya ya 🙏", 400)

    def is_host(domain: str) -> bool:
        return host == domain or host.endswith("." + domain)

    path = parts.path
    if is_host("youtu.be"):
        ok = len(path) > 1
    elif is_host("youtube.com"):
        ok = bool(re.match(r"/(shorts|live|embed)/[\w-]+", path)) or (
            path == "/watch" and "v" in parse_qs(parts.query)
        )
    elif is_host("instagram.com"):
        ok = bool(re.search(r"/(reels?|p|tv|share)/[\w-]+", path))
    elif host in ("vt.tiktok.com", "vm.tiktok.com"):
        ok = len(path) > 1
    elif is_host("tiktok.com"):
        ok = bool(re.search(r"/video/\d+|^/t/\w+", path))
    else:
        raise JobError("Link ini belum didukung. Pakai link YouTube, Instagram, atau TikTok ya 🙏", 400)

    if not ok:
        raise JobError("Ini bukan link satu video. Buka videonya dulu, lalu salin link-nya ya 🙏", 400)
    if path == "/watch" and is_host("youtube.com"):
        # Buang &list=... supaya selalu satu video, bukan playlist.
        return f"https://www.youtube.com/watch?v={quote(parse_qs(parts.query)['v'][0])}"
    return parts._replace(scheme="https").geturl()


def resolve_instagram_share(ydl: yt_dlp.YoutubeDL, url: str) -> str:
    """Link instagram.com/share/... hanya pengalih; yt-dlp butuh alamat aslinya."""
    if not re.match(r"https://([\w-]+\.)?instagram\.com/share/", url):
        return url
    target = check_url(ydl.urlopen(HEADRequest(url)).url)
    if "/share/" in target:
        raise JobError("Tidak ada video di link ini. Coba salin ulang link videonya ya 🙏")
    return target


class YtdlpLog:
    """Catat peringatan yt-dlp: alasan penolakan (429, 403, ...) hanya muncul di sana."""

    def __init__(self) -> None:
        self.warnings: list[str] = []

    def debug(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        self.warnings.append(message)
        log.warning("yt-dlp: %s", message)

    def error(self, message: str) -> None:
        pass  # sudah dicatat oleh endpoint


def explain(error: Exception, warnings: list[str]) -> JobError:
    """Terjemahkan error teknis yt-dlp menjadi kalimat yang mudah dipahami."""
    text = str(error).lower()

    if "[youtube]" in text:
        reasons = " ".join([text, *warnings]).lower()
        blocked = ("not a bot", "error 429", "error 403", "too many requests", "ip is likely being blocked")
        if any(word in reasons for word in blocked):
            return JobError("YouTube sedang menolak server ini 😔 Link TikTok dan Instagram tetap bisa dipakai ya.", 503)

    def has(*words: str) -> bool:
        return any(word in text for word in words)

    if has("not a bot", "rate-limit", "rate limit", "http error 429", "ip address is blocked"):
        return JobError("Server sedang dibatasi oleh platform video. Coba lagi nanti ya 🙏", 503)
    if has("private", "login", "log in", "sign in", "cookies", "members-only", "not available to everyone"):
        return JobError("Video ini privat atau perlu masuk akun, jadi tidak bisa disimpan 🔒")
    if has("geo", "in your country", "from your location"):
        return JobError("Video ini dibatasi di wilayah server, jadi tidak bisa disimpan 🌏")
    if has("unavailable", "not available", "removed", "deleted", "http error 404", "does not exist"):
        return JobError("Videonya tidak ditemukan atau sudah dihapus 😕")
    if has("unsupported url", "no suitable extractor", "no video"):
        return JobError("Tidak ada video di link ini. Coba salin ulang link videonya ya 🙏")
    return JobError("Video belum berhasil diambil. Coba lagi sebentar lagi ya 🙏", 502)


# --------------------------------------------------------------------------
# Unduhan
# --------------------------------------------------------------------------
def remove_dir(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def sweep_stale_dirs() -> None:
    """Jaring pengaman: hapus sisa unduhan bila klien terputus atau server mati mendadak."""
    if not WORK_ROOT.is_dir():
        return
    limit = time.time() - STALE_AFTER_SEC
    for entry in WORK_ROOT.iterdir():
        try:
            if entry.stat().st_mtime < limit:
                remove_dir(entry)
        except OSError:
            pass  # sudah dihapus oleh proses lain


def fetch_video(url: str, quality: str, job_dir: Path, logger: YtdlpLog) -> tuple[Path, str]:
    """Unduh satu video ke job_dir. Mengembalikan (path MP4, judul)."""
    deadline = time.monotonic() + JOB_TIMEOUT_SEC
    max_bytes = MAX_FILESIZE_MB * 1024 * 1024
    received: dict[str, int] = {}  # byte per file (video dan audio terpisah)

    def match_filter(info: dict, *, incomplete: bool = False) -> None:
        if info.get("is_live"):
            raise JobError("Ini siaran langsung. Tunggu sampai selesai, lalu coba lagi ya 📡")
        if (info.get("duration") or 0) > MAX_DURATION_MIN * 60:
            raise JobError(f"Videonya terlalu panjang. Maksimal {MAX_DURATION_MIN} menit ya ⏱️")

    def on_progress(status: dict) -> None:
        received[status.get("filename", "")] = status.get("downloaded_bytes") or 0
        if sum(received.values()) > max_bytes:
            raise JobError(f"Videonya terlalu besar (lebih dari {MAX_FILESIZE_MB} MB). Coba pilih Hemat Kuota 480p ya 📦")
        if time.monotonic() > deadline:
            raise JobError("Videonya terlalu lama diproses. Coba pilih Hemat Kuota 480p ya ⏱️", 504)

    options = {
        "format": FORMAT,
        # H.264 + AAC diutamakan supaya bisa diputar di galeri HP lama sekalipun.
        "format_sort": ["vcodec:h264", f"res:{QUALITY_RES[quality]}", "acodec:aac"],
        "merge_output_format": "mp4",
        "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
        "outtmpl": str(job_dir / "video.%(ext)s"),
        "noplaylist": True,
        "playlist_items": "1",  # postingan Instagram berisi banyak video: ambil yang pertama
        "allowed_extractors": ALLOWED_EXTRACTORS,
        "match_filter": match_filter,
        "progress_hooks": [on_progress],
        "socket_timeout": 20,
        "retries": 3,
        "fragment_retries": 3,
        "cachedir": False,
        "quiet": True,
        "noprogress": True,
        "logger": logger,
        "color": "never",
    }
    if COOKIES_FILE and Path(COOKIES_FILE).is_file():
        # yt-dlp menulis ulang file cookies, jadi pakai salinan.
        options["cookiefile"] = shutil.copy(COOKIES_FILE, job_dir / "cookies.txt")

    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(resolve_instagram_share(ydl, url), download=True) or {}

    files = sorted(job_dir.glob("*.mp4"), key=lambda f: f.stat().st_size)
    if not files:
        raise JobError("Tidak ada video di link ini. Coba salin ulang link videonya ya 🙏")

    if info.get("entries"):
        info = next((entry for entry in info["entries"] if entry), info)
    title = " ".join((info.get("title") or "Video").split())[:120]
    return files[-1], title


# --------------------------------------------------------------------------
# Endpoint
# --------------------------------------------------------------------------
@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "yt_dlp": yt_dlp.version.__version__,
    }


# Sengaja `def` biasa: FastAPI menjalankannya di thread terpisah, sehingga
# yt-dlp yang memblokir tidak menghentikan permintaan lain.
@app.post("/download")
def download(
    body: DownloadRequest,
    request: Request,
    background: BackgroundTasks,
) -> FileResponse:
    sweep_stale_dirs()
    job_dir: Path | None = None
    logger = YtdlpLog()
    try:
        url = check_url(body.url)
        check_quota(client_ip(request))
        if not slots.acquire(timeout=30):
            raise JobError("Server sedang ramai. Coba lagi sebentar lagi ya 🙏", 503)
        try:
            WORK_ROOT.mkdir(parents=True, exist_ok=True)
            job_dir = Path(tempfile.mkdtemp(dir=WORK_ROOT))
            video, title = fetch_video(url, body.quality, job_dir, logger)
        finally:
            slots.release()
    except Exception as error:
        if job_dir:
            remove_dir(job_dir)
        if not isinstance(error, JobError):
            log.warning("Unduhan gagal: %s", error)
            error = explain(error, logger.warnings)
        raise HTTPException(error.status, error.message) from None

    # Folder sementara dihapus setelah file selesai terkirim.
    background.add_task(remove_dir, job_dir)
    safe_name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", title).strip(" .") or "Video"
    return FileResponse(
        video,
        media_type="video/mp4",
        filename=f"{safe_name}.mp4",
        headers={"X-Video-Title": quote(title), "Cache-Control": "no-store"},
    )
