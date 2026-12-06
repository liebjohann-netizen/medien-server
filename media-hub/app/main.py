import asyncio
import json
import os
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", "/medien"))
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
SETTINGS_FILE = DATA_DIR / "hub_settings.json"

AUDIO_SWIPE_URL = os.environ.get("AUDIO_SWIPE_URL", "http://audio-swipe:8083").rstrip("/")

SERVICES = [
    {
        "id": "audio-swipe",
        "name": "AudioSwipe",
        "group": "apps",
        "port": 8083,
        "ts_port": 8083,
        "probe_url": f"{AUDIO_SWIPE_URL}/api/health",
        "icon": "🎧",
        "accent": "#7c6cf6",
        "subtitle": "Hörspiele, Podcasts & Hörbücher swipen",
        "folder": "Podcasts",
    },
    {
        "id": "book-swipe",
        "name": "BookSwipe",
        "group": "apps",
        "port": 8084,
        "ts_port": 8084,
        "probe_url": "http://book-swipe:8084/api/health",
        "icon": "📖",
        "accent": "#10b981",
        "subtitle": "65.000+ freie E-Books swipen",
        "folder": "Buecher",
    },
    {
        "id": "companion",
        "name": "YouTube Downloader",
        "group": "apps",
        "port": 8082,
        "ts_port": 8082,
        "probe_url": "http://companion:8080/",
        "icon": "⬇️",
        "accent": "#ef4444",
        "subtitle": "MeTube Companion · Videos & Audio",
        "folder": "YouTube",
    },
    {
        "id": "syncthing",
        "name": "Syncthing",
        "group": "apps",
        "port": 8384,
        "ts_port": 8384,
        "probe_url": "http://syncthing:8384/rest/noauth/health",
        "icon": "🔄",
        "accent": "#06b6d4",
        "subtitle": "Automatischer Sync → OfflineMedia",
        "folder": "",
    },
]

FOLDER_META = [
    ("YouTube", "YouTube", "#ef4444"),
    ("Podcasts", "Hörspiele & Podcasts", "#7c6cf6"),
    ("Hoerbuecher", "Hörbücher", "#f59e0b"),
    ("Buecher", "Bücher", "#22c55e"),
]

_bg_task: Optional[asyncio.Task] = None


def load_hub_settings() -> Dict[str, Any]:
    defaults = {"youtube_retention_days": 0, "youtube_trash_days": 7}
    try:
        if SETTINGS_FILE.exists():
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            defaults.update(data)
    except Exception:
        pass
    return defaults


def save_hub_settings(updates: Dict[str, Any]) -> Dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cur = load_hub_settings()
    cur.update(updates)
    SETTINGS_FILE.write_text(json.dumps(cur, indent=2), encoding="utf-8")
    return cur


def _scan_dir(path: Path, skip_hidden: bool = True) -> Tuple[int, int]:
    total_bytes = 0
    file_count = 0
    if not path.exists():
        return 0, 0
    for root, dirs, files in os.walk(path):
        if skip_hidden:
            dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fname in files:
            if skip_hidden and fname.startswith("."):
                continue
            fpath = Path(root) / fname
            try:
                st = fpath.stat()
                total_bytes += st.st_size
                file_count += 1
            except OSError:
                pass
    return total_bytes, file_count


def _youtube_cleanup_sync() -> Dict[str, Any]:
    cfg = load_hub_settings()
    retention_days = int(cfg.get("youtube_retention_days") or 0)
    trash_days = int(cfg.get("youtube_trash_days") or 7)
    yt_dir = MEDIA_ROOT / "YouTube"
    trash_dir = yt_dir / ".trash"
    now = time.time()

    moved = 0
    purged = 0

    if retention_days > 0 and yt_dir.exists():
        trash_dir.mkdir(parents=True, exist_ok=True)
        cutoff = now - retention_days * 86400
        for entry in list(yt_dir.iterdir()):
            if entry.name.startswith("."):
                continue
            try:
                st = entry.stat()
                mtime = max(st.st_mtime, st.st_ctime)
                if mtime < cutoff:
                    dest = trash_dir / entry.name
                    if dest.exists():
                        if dest.is_dir():
                            shutil.rmtree(dest, ignore_errors=True)
                        else:
                            dest.unlink(missing_ok=True)
                    shutil.move(str(entry), str(dest))
                    moved += 1
            except OSError:
                pass

    if trash_dir.exists() and trash_days >= 0:
        cutoff_trash = now - trash_days * 86400
        for entry in list(trash_dir.iterdir()):
            try:
                st = entry.stat()
                if trash_days == 0 or st.st_mtime < cutoff_trash:
                    if entry.is_dir():
                        shutil.rmtree(entry, ignore_errors=True)
                    else:
                        entry.unlink(missing_ok=True)
                    purged += 1
            except OSError:
                pass

    return {"moved_to_trash": moved, "purged_from_trash": purged}


def _empty_youtube_trash_sync() -> Dict[str, Any]:
    trash_dir = MEDIA_ROOT / "YouTube" / ".trash"
    removed = 0
    freed_bytes = 0
    if trash_dir.exists():
        for entry in list(trash_dir.iterdir()):
            try:
                if entry.is_dir():
                    sz, _ = _scan_dir(entry, skip_hidden=False)
                    shutil.rmtree(entry, ignore_errors=True)
                    freed_bytes += sz
                else:
                    freed_bytes += entry.stat().st_size
                    entry.unlink(missing_ok=True)
                removed += 1
            except OSError:
                pass
    return {"removed": removed, "freed_bytes": freed_bytes}


async def _cleanup_loop() -> None:
    await asyncio.sleep(30)
    while True:
        try:
            await asyncio.to_thread(_youtube_cleanup_sync)
        except Exception:
            pass
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _bg_task
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _bg_task = asyncio.create_task(_cleanup_loop())
    try:
        yield
    finally:
        if _bg_task:
            _bg_task.cancel()
            try:
                await _bg_task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="Medien-Cockpit", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class AudioSettingsPatch(BaseModel):
    default_auto_next: Optional[bool] = None
    default_keep_ahead: Optional[int] = None
    worker_interval_minutes: Optional[int] = None


class YoutubeSettingsPatch(BaseModel):
    youtube_retention_days: Optional[int] = None
    youtube_trash_days: Optional[int] = None


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/health")
async def health():
    return {"ok": True, "ts": time.time()}


async def _probe_service(client: httpx.AsyncClient, svc: Dict[str, Any]) -> Dict[str, Any]:
    t0 = time.monotonic()
    online = False
    try:
        r = await client.get(svc["probe_url"], timeout=3.0)
        online = r.status_code < 500
    except Exception:
        online = False
    return {
        "id": svc["id"],
        "name": svc["name"],
        "group": svc["group"],
        "port": svc["port"],
        "ts_port": svc.get("ts_port", svc["port"]),
        "icon": svc["icon"],
        "accent": svc["accent"],
        "subtitle": svc["subtitle"],
        "folder": svc["folder"],
        "online": online,
        "latency_ms": round((time.monotonic() - t0) * 1000),
    }


def _collect_storage_sync() -> Dict[str, Any]:
    folders = []
    total_media_bytes = 0
    for dirname, label, color in FOLDER_META:
        b, cnt = _scan_dir(MEDIA_ROOT / dirname, skip_hidden=True)
        total_media_bytes += b
        folders.append(
            {
                "id": dirname,
                "label": label,
                "color": color,
                "bytes": b,
                "files": cnt,
            }
        )

    trash_bytes, trash_files = _scan_dir(MEDIA_ROOT / "YouTube" / ".trash", skip_hidden=False)
    disk_free = 0
    disk_total = 0
    try:
        du = shutil.disk_usage(MEDIA_ROOT if MEDIA_ROOT.exists() else Path("/"))
        disk_free = du.free
        disk_total = du.total
    except OSError:
        pass

    return {
        "folders": folders,
        "total_media_bytes": total_media_bytes,
        "youtube_trash": {"bytes": trash_bytes, "files": trash_files},
        "disk_free_bytes": disk_free,
        "disk_total_bytes": disk_total,
    }


@app.get("/api/overview")
async def overview():
    async with httpx.AsyncClient(follow_redirects=True) as client:
        svc_tasks = [_probe_service(client, s) for s in SERVICES]
        audio_status_task = client.get(f"{AUDIO_SWIPE_URL}/api/status", timeout=4.0)
        storage_task = asyncio.to_thread(_collect_storage_sync)

        results = await asyncio.gather(
            *svc_tasks, audio_status_task, storage_task, return_exceptions=True
        )

    services = [r for r in results[: len(SERVICES)] if isinstance(r, dict)]
    audio_resp = results[len(SERVICES)]
    storage = results[len(SERVICES) + 1] if isinstance(results[len(SERVICES) + 1], dict) else {}

    audio_status = None
    if isinstance(audio_resp, httpx.Response) and audio_resp.status_code == 200:
        try:
            audio_status = audio_resp.json()
        except Exception:
            audio_status = None

    return {
        "services": services,
        "storage": storage,
        "audio_swipe": audio_status,
        "youtube": load_hub_settings(),
    }


@app.patch("/api/audio-settings")
async def patch_audio_settings(payload: AudioSettingsPatch):
    body = {k: v for k, v in payload.model_dump().items() if v is not None}
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            r = await client.patch(f"{AUDIO_SWIPE_URL}/api/settings", json=body)
            r.raise_for_status()
            return r.json()
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"AudioSwipe nicht erreichbar: {exc}")


@app.post("/api/audio-worker/run")
async def run_audio_worker():
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            r = await client.post(f"{AUDIO_SWIPE_URL}/api/worker/run")
            r.raise_for_status()
            return r.json()
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"AudioSwipe Worker-Fehler: {exc}")


@app.patch("/api/youtube-settings")
async def patch_youtube_settings(payload: YoutubeSettingsPatch):
    updates: Dict[str, Any] = {}
    if payload.youtube_retention_days is not None:
        updates["youtube_retention_days"] = max(0, min(365, payload.youtube_retention_days))
    if payload.youtube_trash_days is not None:
        updates["youtube_trash_days"] = max(0, min(365, payload.youtube_trash_days))
    return {"ok": True, "youtube": save_hub_settings(updates)}


@app.post("/api/youtube/cleanup")
async def run_youtube_cleanup():
    res = await asyncio.to_thread(_youtube_cleanup_sync)
    return {"ok": True, **res}


@app.post("/api/youtube/empty-trash")
async def empty_youtube_trash():
    res = await asyncio.to_thread(_empty_youtube_trash_sync)
    return {"ok": True, **res}


# Drag & drop upload: the file lands in the root of the matching synced folder;
# auto-sort-media then files books by genre and videos by category.
UPLOAD_TARGETS = {
    **dict.fromkeys([".epub", ".pdf", ".cbz", ".cbr", ".mobi"], "Buecher"),
    **dict.fromkeys([".mp4", ".mkv", ".webm", ".m4v", ".mov"], "YouTube"),
    **dict.fromkeys([".mp3", ".m4a", ".m4b", ".opus", ".ogg", ".flac", ".aac", ".wav"], "Hoerbuecher"),
}


@app.put("/api/upload")
async def upload(request: Request, name: str):
    fname = Path(name).name.strip()
    folder = UPLOAD_TARGETS.get(Path(fname).suffix.lower())
    if not fname or fname.startswith(".") or not folder:
        raise HTTPException(415, f"Dateityp nicht unterstützt: {fname or name}")
    dest_dir = MEDIA_ROOT / folder
    tmp_dir = MEDIA_ROOT / ".uploads"  # outside the synced folders, same filesystem
    tmp_dir.mkdir(exist_ok=True)
    tmp = tmp_dir / f"{time.time_ns()}-{fname}"
    try:
        with tmp.open("wb") as fh:
            async for chunk in request.stream():
                fh.write(chunk)
        dest, n = dest_dir / fname, 2
        while dest.exists():
            dest = dest_dir / f"{Path(fname).stem} ({n}){Path(fname).suffix}"
            n += 1
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return {"ok": True, "folder": folder, "name": dest.name}
