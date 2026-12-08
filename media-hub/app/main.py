import asyncio
import json
import os
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import sorter

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", "/medien"))
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
SETTINGS_FILE = DATA_DIR / "hub_settings.json"

AUDIO_SWIPE_URL = os.environ.get("AUDIO_SWIPE_URL", "http://audio-swipe:8083").rstrip("/")
BOOK_SWIPE_URL = os.environ.get("BOOK_SWIPE_URL", "http://book-swipe:8084").rstrip("/")
MEDIATHEK_SWIPE_URL = os.environ.get("MEDIATHEK_SWIPE_URL", "http://mediathek-swipe:8085").rstrip("/")
METUBE_URL = os.environ.get("METUBE_URL", "http://metube:8081").rstrip("/")
COMPANION_URL = os.environ.get("COMPANION_URL", "http://companion:8080").rstrip("/")
SYNCTHING_URL = os.environ.get("SYNCTHING_URL", "http://syncthing:8384").rstrip("/")

SERVICES: List[Dict[str, Any]] = [
    {
        "id": "companion",
        "name": "YouTube Downloader",
        "group": "discover",
        "port": 8082,
        "ts_port": 8082,
        "probe_url": f"{COMPANION_URL}/",
        "icon": "youtube",
        "subtitle": "MeTube Companion · Videos & Audio",
        "folder": "YouTube",
    },
    {
        "id": "mediathek-swipe",
        "name": "MediathekSwipe",
        "group": "discover",
        "port": 8085,
        "ts_port": 8085,
        "probe_url": f"{MEDIATHEK_SWIPE_URL}/api/health",
        "icon": "tv",
        "subtitle": "ARD · ZDF · ARTE · 3sat · funk · Phoenix",
        "folder": "YouTube",
    },
    {
        "id": "audio-swipe",
        "name": "AudioSwipe",
        "group": "discover",
        "port": 8083,
        "ts_port": 8083,
        "probe_url": f"{AUDIO_SWIPE_URL}/api/health",
        "icon": "headphones",
        "subtitle": "Hörspiele, Podcasts & Hörbücher",
        "folder": "Podcasts",
    },
    {
        "id": "book-swipe",
        "name": "BookSwipe",
        "group": "discover",
        "port": 8084,
        "ts_port": 8084,
        "probe_url": f"{BOOK_SWIPE_URL}/api/health",
        "icon": "book",
        "subtitle": "Freie E-Books · Project Gutenberg",
        "folder": "Buecher",
    },
    {
        "id": "metube",
        "name": "MeTube",
        "group": "system",
        "port": 8081,
        "ts_port": 8081,
        "probe_url": f"{METUBE_URL}/version",
        "icon": "download",
        "subtitle": "yt-dlp Download-Warteschlange & Verlauf",
        "folder": "YouTube",
    },
    {
        "id": "syncthing",
        "name": "Syncthing",
        "group": "system",
        "port": 8384,
        "ts_port": 8384,
        "probe_url": f"{SYNCTHING_URL}/rest/noauth/health",
        "icon": "sync",
        "subtitle": "Senden & Empfangen · Sync zu OfflineMedia",
        "folder": "",
    },
]

AUDIO_EXTS = {".mp3", ".m4a", ".m4b", ".opus", ".ogg", ".flac", ".wav", ".aac"}
ALL_BOOK_EXTS = {".epub", ".pdf", ".cbz", ".cbr", ".mobi"}

FOLDER_META = [
    ("YouTube", "Videos", sorter.VIDEO_EXTS, "Videos"),
    ("Podcasts", "Podcasts", AUDIO_EXTS, "Folgen"),
    ("Hoerbuecher", "Hörbücher", AUDIO_EXTS, "Dateien"),
    ("Buecher", "Bücher", ALL_BOOK_EXTS, "Bücher"),
]

DEFAULT_HUB_SETTINGS: Dict[str, Any] = {
    "youtube_retention_days": 0,
    "youtube_trash_days": 7,
    "youtube_protected_folders": ["Serien", "Mediathek", "Musik", "YouTube Audio", "Studyflix"],
    "cleanup_interval_hours": 6,
    "auto_delete_orphan_sidecars": True,
    "auto_sort_enabled": True,
    "auto_sort_on_upload": True,
    "auto_sort_videos": True,
    "auto_sort_books": True,
    "upload_audio_target": "Hoerbuecher",
    "southpark_enabled": True,
    "southpark_target_count": 4,
    "disk_warn_free_gb": 20,
    "auto_refresh_seconds": 30,
}

_bg_task: Optional[asyncio.Task] = None


def load_hub_settings() -> Dict[str, Any]:
    cfg = dict(DEFAULT_HUB_SETTINGS)
    cfg["youtube_protected_folders"] = list(DEFAULT_HUB_SETTINGS["youtube_protected_folders"])
    try:
        if SETTINGS_FILE.exists():
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update(data)
    except Exception:
        pass
    if not isinstance(cfg.get("youtube_protected_folders"), list):
        cfg["youtube_protected_folders"] = list(DEFAULT_HUB_SETTINGS["youtube_protected_folders"])
    if cfg.get("upload_audio_target") not in ("Hoerbuecher", "Podcasts"):
        cfg["upload_audio_target"] = "Hoerbuecher"
    return cfg


def save_hub_settings(updates: Dict[str, Any]) -> Dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cur = load_hub_settings()
    cur.update(updates)
    SETTINGS_FILE.write_text(json.dumps(cur, indent=2, ensure_ascii=False), encoding="utf-8")
    return cur


def _scan_dir(
    path: Path,
    skip_hidden: bool = True,
    item_exts: Optional[set] = None,
) -> Tuple[int, int, int]:
    """Return (total_bytes, total_files, matching_item_count)."""
    total_bytes = 0
    file_count = 0
    item_count = 0
    if not path.exists():
        return 0, 0, 0
    for root, dirs, files in os.walk(path):
        if skip_hidden:
            dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fname in files:
            if skip_hidden and (fname.startswith(".") or ".syncthing." in fname):
                continue
            fpath = Path(root) / fname
            try:
                st = fpath.stat()
                total_bytes += st.st_size
                file_count += 1
                if item_exts is None or fpath.suffix.lower() in item_exts:
                    item_count += 1
            except OSError:
                pass
    return total_bytes, file_count, item_count


def _youtube_cleanup_sync() -> Dict[str, Any]:
    cfg = load_hub_settings()
    retention_days = int(cfg.get("youtube_retention_days") or 0)
    trash_days = int(cfg.get("youtube_trash_days") or 7)
    protected = set(cfg.get("youtube_protected_folders") or [])
    yt_dir = MEDIA_ROOT / "YouTube"
    trash_dir = yt_dir / ".trash"
    now = time.time()

    moved = 0
    purged = 0

    if retention_days > 0 and yt_dir.exists():
        trash_dir.mkdir(parents=True, exist_ok=True)
        cutoff = now - retention_days * 86400
        for root, dirs, files in os.walk(yt_dir):
            root_path = Path(root)
            rel_root = root_path.relative_to(yt_dir)
            if rel_root == Path("."):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d not in protected]
            else:
                dirs[:] = [d for d in dirs if not d.startswith(".")]

            for fname in list(files):
                if fname.startswith(".") or ".syncthing." in fname:
                    continue
                fpath = root_path / fname
                if fpath.suffix.lower() not in sorter.VIDEO_EXTS:
                    continue
                try:
                    st = fpath.stat()
                    if st.st_mtime < cutoff:
                        dest_dir = trash_dir / rel_root if rel_root != Path(".") else trash_dir
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        stem = fpath.stem
                        for ext in [fpath.suffix, ".jpg", ".jpeg", ".webp", ".png", ".nfo"]:
                            src = root_path / f"{stem}{ext}"
                            if src.exists() and src.is_file():
                                dst = dest_dir / src.name
                                if dst.exists():
                                    dst.unlink(missing_ok=True)
                                shutil.move(str(src), str(dst))
                                try:
                                    os.utime(dst, None)
                                except OSError:
                                    pass
                        moved += 1
                except OSError:
                    pass

    if trash_dir.exists() and trash_days >= 0:
        cutoff_trash = now - trash_days * 86400
        for root, dirs, files in os.walk(trash_dir, topdown=False):
            root_path = Path(root)
            for fname in files:
                fpath = root_path / fname
                try:
                    st = fpath.stat()
                    if trash_days == 0 or st.st_mtime < cutoff_trash:
                        fpath.unlink(missing_ok=True)
                        purged += 1
                except OSError:
                    pass
            if root_path != trash_dir:
                try:
                    if not any(root_path.iterdir()):
                        root_path.rmdir()
                except OSError:
                    pass

    orphans_removed = 0
    if cfg.get("auto_delete_orphan_sidecars", True):
        res = sorter.clean_orphan_sidecars(MEDIA_ROOT)
        orphans_removed = res["removed"]

    return {
        "moved_to_trash": moved,
        "purged_from_trash": purged,
        "orphans_removed": orphans_removed,
    }


def _empty_youtube_trash_sync() -> Dict[str, Any]:
    trash_dir = MEDIA_ROOT / "YouTube" / ".trash"
    removed = 0
    freed_bytes = 0
    if trash_dir.exists():
        for entry in list(trash_dir.iterdir()):
            try:
                if entry.is_dir():
                    sz, cnt, _ = _scan_dir(entry, skip_hidden=False)
                    shutil.rmtree(entry, ignore_errors=True)
                    freed_bytes += sz
                    removed += max(1, cnt)
                else:
                    freed_bytes += entry.stat().st_size
                    entry.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                pass
    return {"removed": removed, "freed_bytes": freed_bytes}


def _empty_syncthing_versions_sync() -> Dict[str, Any]:
    removed = 0
    freed_bytes = 0
    for dirname, _, _, _ in FOLDER_META:
        vdir = MEDIA_ROOT / dirname / ".stversions"
        if not vdir.exists():
            continue
        for entry in list(vdir.iterdir()):
            try:
                if entry.is_dir():
                    sz, cnt, _ = _scan_dir(entry, skip_hidden=False)
                    shutil.rmtree(entry, ignore_errors=True)
                    freed_bytes += sz
                    removed += max(1, cnt)
                else:
                    freed_bytes += entry.stat().st_size
                    entry.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                pass
    return {"removed": removed, "freed_bytes": freed_bytes}


def _run_auto_sort_sync(min_age_secs: int = 0) -> Dict[str, int]:
    cfg = load_hub_settings()
    books_sorted = 0
    videos_sorted = 0
    if cfg.get("auto_sort_books", True):
        books_sorted = sorter.sort_new_books(MEDIA_ROOT, min_age_secs=min_age_secs)
    if cfg.get("auto_sort_videos", True):
        videos_sorted = sorter.sort_new_youtube_videos(MEDIA_ROOT, min_age_secs=min_age_secs)
    return {"books_sorted": books_sorted, "videos_sorted": videos_sorted}


async def _background_loop() -> None:
    await asyncio.sleep(45)
    last_cleanup = 0.0
    last_sort = 0.0
    while True:
        now = time.monotonic()
        cfg = load_hub_settings()

        cleanup_interval = max(1, int(cfg.get("cleanup_interval_hours") or 6)) * 3600
        if now - last_cleanup >= cleanup_interval:
            try:
                await asyncio.to_thread(_youtube_cleanup_sync)
            except Exception:
                pass
            last_cleanup = now

        if cfg.get("auto_sort_enabled", True) and (now - last_sort >= 120):
            try:
                await asyncio.to_thread(_run_auto_sort_sync, 30)
            except Exception:
                pass
            last_sort = now

        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _bg_task
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _bg_task = asyncio.create_task(_background_loop())
    try:
        yield
    finally:
        if _bg_task:
            _bg_task.cancel()
            try:
                await _bg_task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="OfflineMedia Cockpit", version="2.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------- Pydantic Models ----------


class AudioSettingsPatch(BaseModel):
    default_auto_next: Optional[bool] = None
    default_keep_ahead: Optional[int] = None
    worker_interval_minutes: Optional[int] = None


class YoutubeSettingsPatch(BaseModel):
    youtube_retention_days: Optional[int] = None
    youtube_trash_days: Optional[int] = None


class HubSettingsPatch(BaseModel):
    youtube_retention_days: Optional[int] = None
    youtube_trash_days: Optional[int] = None
    youtube_protected_folders: Optional[List[str]] = None
    cleanup_interval_hours: Optional[int] = None
    auto_delete_orphan_sidecars: Optional[bool] = None
    auto_sort_enabled: Optional[bool] = None
    auto_sort_on_upload: Optional[bool] = None
    auto_sort_videos: Optional[bool] = None
    auto_sort_books: Optional[bool] = None
    upload_audio_target: Optional[str] = None
    southpark_enabled: Optional[bool] = None
    southpark_target_count: Optional[int] = None
    disk_warn_free_gb: Optional[int] = None
    auto_refresh_seconds: Optional[int] = None


class MeTubeAddPayload(BaseModel):
    url: str
    folder: str = ""
    audio_only: bool = False


# ---------- Helpers ----------


async def _probe_service(client: httpx.AsyncClient, svc: Dict[str, Any]) -> Dict[str, Any]:
    t0 = time.monotonic()
    online = False
    try:
        r = await client.get(svc["probe_url"], timeout=2.5)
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
        "subtitle": svc["subtitle"],
        "folder": svc["folder"],
        "online": online,
        "latency_ms": round((time.monotonic() - t0) * 1000),
    }


async def _fetch_json(client: httpx.AsyncClient, url: str, timeout: float = 3.0) -> Optional[Dict[str, Any]]:
    try:
        r = await client.get(url, timeout=timeout)
        if r.status_code == 200:
            data = r.json()
            return data if isinstance(data, dict) else None
    except Exception:
        pass
    return None


LIBRARY_ROOT_NAME = "Bibliothek"  # ~/Medien/Bibliothek/<Sammlung>/<Thema> ↔ ~/Medien/YouTube/<Sammlung>/<Thema>


def _library_topic_dirs(collection: str, topic: str) -> Tuple[Path, Path]:
    return (MEDIA_ROOT / LIBRARY_ROOT_NAME / collection / topic, MEDIA_ROOT / "YouTube" / collection / topic)


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.samefile(b)
    except OSError:
        return False


def _library_state_sync() -> List[Dict[str, Any]]:
    """Server-Bibliothek pro Thema: wie viel davon ist per Hardlink aufs Handy verlinkt?"""
    root = MEDIA_ROOT / LIBRARY_ROOT_NAME
    topics: List[Dict[str, Any]] = []
    if not root.is_dir():
        return topics
    for coll in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        for tdir in sorted(p for p in coll.iterdir() if p.is_dir() and not p.name.startswith(".")):
            _, phone_dir = _library_topic_dirs(coll.name, tdir.name)
            videos = phone_videos = 0
            size = phone_size = 0
            for f in tdir.iterdir():
                if f.name.startswith(".") or f.suffix.lower() not in sorter.VIDEO_EXTS:
                    continue
                try:
                    fsize = f.stat().st_size
                except OSError:
                    continue
                videos += 1
                size += fsize
                if _same_file(f, phone_dir / f.name):
                    phone_videos += 1
                    phone_size += fsize
            if videos:
                topics.append({
                    "collection": coll.name,
                    "topic": tdir.name,
                    "videos": videos,
                    "bytes": size,
                    "phone_videos": phone_videos,
                    "phone_bytes": phone_size,
                })
    return topics


def _library_set_phone_sync(collection: str, topic: str, on_phone: bool) -> Dict[str, Any]:
    root = MEDIA_ROOT / LIBRARY_ROOT_NAME
    # Nur existierende, direkte Unterordner zulassen (kein Pfad-Trick über ../)
    known = {(t["collection"], t["topic"]) for t in _library_state_sync()}
    if (collection, topic) not in known:
        raise HTTPException(404, "Thema nicht in der Bibliothek gefunden")
    src_dir, phone_dir = _library_topic_dirs(collection, topic)
    changed = 0
    if on_phone:
        phone_dir.mkdir(parents=True, exist_ok=True)
        for f in sorted(src_dir.iterdir()):
            if f.name.startswith(".") or not f.is_file():
                continue
            dst = phone_dir / f.name
            if dst.exists():
                continue
            try:
                os.link(f, dst)
                if f.suffix.lower() in sorter.VIDEO_EXTS:
                    changed += 1
            except OSError:
                pass
    else:
        if phone_dir.is_dir():
            for dst in list(phone_dir.iterdir()):
                # Nur Hardlinks auf die Bibliothek entfernen: das Original bleibt immer erhalten
                if _same_file(dst, src_dir / dst.name):
                    dst.unlink()
                    if dst.suffix.lower() in sorter.VIDEO_EXTS:
                        changed += 1
            try:
                phone_dir.rmdir()
            except OSError:
                pass
    return {"ok": True, "changed": changed}


def _collect_local_state_sync() -> Dict[str, Any]:
    folders = []
    total_media_bytes = 0
    stversions_bytes = 0
    stversions_files = 0

    for dirname, label, exts, unit in FOLDER_META:
        fpath = MEDIA_ROOT / dirname
        b, cnt, items = _scan_dir(fpath, skip_hidden=True, item_exts=exts)
        total_media_bytes += b
        folders.append(
            {
                "id": dirname,
                "label": label,
                "bytes": b,
                "files": cnt,
                "items": items,
                "unit": unit,
            }
        )
        vb, vcnt, _ = _scan_dir(fpath / ".stversions", skip_hidden=False)
        stversions_bytes += vb
        stversions_files += vcnt

    trash_bytes, trash_files, _ = _scan_dir(MEDIA_ROOT / "YouTube" / ".trash", skip_hidden=False)
    mediathek_bytes, _, mediathek_items = _scan_dir(
        MEDIA_ROOT / "YouTube" / "Mediathek", skip_hidden=True, item_exts=sorter.VIDEO_EXTS
    )
    yt_audio_bytes, _, yt_audio_items = _scan_dir(
        MEDIA_ROOT / "YouTube" / sorter.YOUTUBE_AUDIO_CATEGORY, skip_hidden=True, item_exts=AUDIO_EXTS
    )

    disk_free = 0
    disk_total = 0
    try:
        du = shutil.disk_usage(MEDIA_ROOT if MEDIA_ROOT.exists() else Path("/"))
        disk_free = du.free
        disk_total = du.total
    except OSError:
        pass

    # OfflineMedia YouTube feedback events (.offlinemedia-events.json)
    events_summary = {"total": 0, "likes": 0, "dislikes": 0, "neutral": 0, "latest_ts": 0}
    events_file = MEDIA_ROOT / "YouTube" / ".offlinemedia-events.json"
    if events_file.exists():
        try:
            raw = json.loads(events_file.read_text(encoding="utf-8"))
            events = raw.get("events") if isinstance(raw, dict) else {}
            if isinstance(events, dict):
                events_summary["total"] = len(events)
                for ev in events.values():
                    if not isinstance(ev, dict):
                        continue
                    rating = str(ev.get("rating", "")).lower()
                    if rating == "like":
                        events_summary["likes"] += 1
                    elif rating == "dislike":
                        events_summary["dislikes"] += 1
                    else:
                        events_summary["neutral"] += 1
                    ts = int(ev.get("updatedAt") or 0)
                    if ts > events_summary["latest_ts"]:
                        events_summary["latest_ts"] = ts
        except Exception:
            pass

    # OfflineMedia books state (.offlinemedia-books.json & .books-meta.json)
    books_state = {"read_count": 0, "kept_count": 0, "meta_indexed": 0, "meta_with_desc": 0}
    books_state_file = MEDIA_ROOT / "Buecher" / ".offlinemedia-books.json"
    if books_state_file.exists():
        try:
            raw = json.loads(books_state_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                books_state["read_count"] = len(raw.get("read") or [])
                books_state["kept_count"] = len(raw.get("kept") or [])
        except Exception:
            pass

    books_meta_file = MEDIA_ROOT / "Buecher" / ".books-meta.json"
    if books_meta_file.exists():
        try:
            raw = json.loads(books_meta_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                books_state["meta_indexed"] = len(raw)
                books_state["meta_with_desc"] = sum(
                    1 for v in raw.values() if isinstance(v, dict) and v.get("desc")
                )
        except Exception:
            pass

    # South Park rolling buffer state
    sp_dir = MEDIA_ROOT / "YouTube" / "Serien" / "South Park"
    sp_local = 0
    if sp_dir.exists():
        sp_local = sum(
            1
            for f in sp_dir.iterdir()
            if f.is_file() and f.suffix.lower() in sorter.VIDEO_EXTS and ".syncthing." not in f.name
        )
    sp_delivered_count = 0
    sp_last_ep = ""
    sp_queue_file = MEDIA_ROOT / "YouTube" / ".southpark-queue.json"
    if sp_queue_file.exists():
        try:
            raw = json.loads(sp_queue_file.read_text(encoding="utf-8"))
            delivered = raw.get("delivered") if isinstance(raw, dict) else []
            if isinstance(delivered, list):
                sp_delivered_count = len(delivered)
                if delivered:
                    sp_last_ep = str(delivered[-1])
        except Exception:
            pass

    unsorted = sorter.count_unsorted(MEDIA_ROOT)
    orphans = sorter.find_orphan_sidecars(MEDIA_ROOT)
    orphan_bytes = 0
    for p in orphans:
        try:
            orphan_bytes += p.stat().st_size
        except OSError:
            pass

    video_folders = sorter.list_video_folders(MEDIA_ROOT)

    return {
        "storage": {
            "folders": folders,
            "total_media_bytes": total_media_bytes,
            "youtube_trash": {"bytes": trash_bytes, "files": trash_files},
            "syncthing_versions": {"bytes": stversions_bytes, "files": stversions_files},
            "mediathek": {"bytes": mediathek_bytes, "items": mediathek_items},
            "youtube_audio": {"bytes": yt_audio_bytes, "items": yt_audio_items},
            "disk_free_bytes": disk_free,
            "disk_total_bytes": disk_total,
            "library": _library_state_sync(),
        },
        "offlinemedia": {
            "events": events_summary,
            "books": books_state,
            "southpark": {
                # ponytail: private add-on (script not in the public repo); card hidden without its folder/queue
                "available": sp_dir.exists() or sp_queue_file.exists(),
                "local_count": sp_local,
                "delivered_count": sp_delivered_count,
                "last_episode": sp_last_ep,
            },
            "unsorted": unsorted,
            "orphans": {"count": len(orphans), "bytes": orphan_bytes},
            "video_folders": video_folders,
        },
    }


BLOCK_MARKERS = ("HTTP Error 429", "Too Many Requests", "confirm you", "not a bot", "rate-limited")
GUARD_STATE_FILE = DATA_DIR / "download-guard.json"


def _read_guard_state() -> Optional[Dict[str, Any]]:
    if not GUARD_STATE_FILE.exists():
        return None
    try:
        raw = json.loads(GUARD_STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {
                "last_block": float(raw.get("last_block") or 0),
                "last_retry": float(raw.get("last_retry") or 0),
                "next_retry_at": float(raw.get("next_retry_at") or 0),
                "cooldown": int(raw.get("cooldown") or 0),
                "probe_mode": bool(raw.get("probe_mode", False)),
            }
    except Exception:
        pass
    return None


def _summarize_metube(raw: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    queue = raw.get("queue", [])
    done = raw.get("done", [])
    if isinstance(queue, dict):
        queue = list(queue.values())
    if isinstance(done, dict):
        done = list(done.values())
    active = []
    for item in queue[:6]:
        if isinstance(item, dict):
            active.append(
                {
                    "title": item.get("title") or item.get("url") or "Download",
                    "status": item.get("status") or "queued",
                    "percent": item.get("percent"),
                    "folder": item.get("folder") or "",
                }
            )
    finished_count = 0
    error_count = 0
    blocked_count = 0
    for item in done:
        if not isinstance(item, dict):
            continue
        st = item.get("status")
        if st == "finished":
            finished_count += 1
        elif st == "error":
            error_count += 1
            txt = f"{item.get('msg') or ''} {item.get('error') or ''}"
            if any(m in txt for m in BLOCK_MARKERS):
                blocked_count += 1
    return {
        "queue_count": len(queue),
        "done_count": len(done),
        "finished_count": finished_count,
        "error_count": error_count,
        "blocked_count": blocked_count,
        "guard": _read_guard_state(),
        "active": active,
    }


# ---------- Routes ----------


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/health")
async def health():
    return {"ok": True, "ts": time.time()}


@app.get("/api/overview")
async def overview():
    async with httpx.AsyncClient(follow_redirects=True) as client:
        svc_tasks = [_probe_service(client, s) for s in SERVICES]
        audio_task = _fetch_json(client, f"{AUDIO_SWIPE_URL}/api/status")
        book_task = _fetch_json(client, f"{BOOK_SWIPE_URL}/api/status")
        mediathek_task = _fetch_json(client, f"{MEDIATHEK_SWIPE_URL}/api/status")
        metube_task = _fetch_json(client, f"{METUBE_URL}/history")
        local_task = asyncio.to_thread(_collect_local_state_sync)

        results = await asyncio.gather(
            *svc_tasks,
            audio_task,
            book_task,
            mediathek_task,
            metube_task,
            local_task,
            return_exceptions=True,
        )

    n = len(SERVICES)
    services = [r for r in results[:n] if isinstance(r, dict)]
    audio_status = results[n] if isinstance(results[n], dict) else None
    book_status = results[n + 1] if isinstance(results[n + 1], dict) else None
    mediathek_status = results[n + 2] if isinstance(results[n + 2], dict) else None
    metube_raw = results[n + 3] if isinstance(results[n + 3], dict) else None
    local = results[n + 4] if isinstance(results[n + 4], dict) else {}

    settings = load_hub_settings()

    return {
        "services": services,
        "storage": local.get("storage", {}),
        "offlinemedia": local.get("offlinemedia", {}),
        "audio_swipe": audio_status,
        "book_swipe": book_status,
        "mediathek_swipe": mediathek_status,
        "metube": _summarize_metube(metube_raw),
        "settings": settings,
        "youtube": {
            "youtube_retention_days": settings["youtube_retention_days"],
            "youtube_trash_days": settings["youtube_trash_days"],
        },
    }


@app.patch("/api/settings")
async def patch_settings(payload: HubSettingsPatch):
    updates: Dict[str, Any] = {}
    if payload.youtube_retention_days is not None:
        updates["youtube_retention_days"] = max(0, min(365, payload.youtube_retention_days))
    if payload.youtube_trash_days is not None:
        updates["youtube_trash_days"] = max(0, min(365, payload.youtube_trash_days))
    if payload.youtube_protected_folders is not None:
        clean = []
        for f in payload.youtube_protected_folders:
            name = Path(str(f)).name.strip()
            if name and not name.startswith(".") and name not in clean:
                clean.append(name)
        updates["youtube_protected_folders"] = clean
    if payload.cleanup_interval_hours is not None:
        updates["cleanup_interval_hours"] = max(1, min(168, payload.cleanup_interval_hours))
    if payload.auto_delete_orphan_sidecars is not None:
        updates["auto_delete_orphan_sidecars"] = bool(payload.auto_delete_orphan_sidecars)
    if payload.auto_sort_enabled is not None:
        updates["auto_sort_enabled"] = bool(payload.auto_sort_enabled)
    if payload.auto_sort_on_upload is not None:
        updates["auto_sort_on_upload"] = bool(payload.auto_sort_on_upload)
    if payload.auto_sort_videos is not None:
        updates["auto_sort_videos"] = bool(payload.auto_sort_videos)
    if payload.auto_sort_books is not None:
        updates["auto_sort_books"] = bool(payload.auto_sort_books)
    if payload.upload_audio_target is not None:
        if payload.upload_audio_target not in ("Hoerbuecher", "Podcasts"):
            raise HTTPException(status_code=400, detail="Ungültiger Audio-Zielordner.")
        updates["upload_audio_target"] = payload.upload_audio_target
    if payload.southpark_enabled is not None:
        updates["southpark_enabled"] = bool(payload.southpark_enabled)
    if payload.southpark_target_count is not None:
        updates["southpark_target_count"] = max(1, min(12, payload.southpark_target_count))
    if payload.disk_warn_free_gb is not None:
        updates["disk_warn_free_gb"] = max(5, min(500, payload.disk_warn_free_gb))
    if payload.auto_refresh_seconds is not None:
        updates["auto_refresh_seconds"] = max(0, min(300, payload.auto_refresh_seconds))

    saved = save_hub_settings(updates)
    return {"ok": True, "settings": saved}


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
    saved = save_hub_settings(updates)
    return {"ok": True, "youtube": saved, "settings": saved}


@app.post("/api/youtube/cleanup")
async def run_youtube_cleanup():
    res = await asyncio.to_thread(_youtube_cleanup_sync)
    return {"ok": True, **res}


@app.post("/api/youtube/empty-trash")
async def empty_youtube_trash():
    res = await asyncio.to_thread(_empty_youtube_trash_sync)
    return {"ok": True, **res}


@app.post("/api/syncthing/empty-versions")
async def empty_syncthing_versions():
    res = await asyncio.to_thread(_empty_syncthing_versions_sync)
    return {"ok": True, **res}


class LibraryPhonePatch(BaseModel):
    collection: str
    topic: str
    on_phone: bool


@app.post("/api/library/phone")
async def library_phone(payload: LibraryPhonePatch):
    return await asyncio.to_thread(_library_set_phone_sync, payload.collection, payload.topic, payload.on_phone)


@app.post("/api/sort/run")
async def run_sort_now():
    res = await asyncio.to_thread(_run_auto_sort_sync, 0)
    return {"ok": True, **res}


@app.post("/api/orphans/clean")
async def clean_orphans():
    res = await asyncio.to_thread(sorter.clean_orphan_sidecars, MEDIA_ROOT)
    return {"ok": True, **res}


@app.post("/api/swipe/reset/{service_id}")
async def reset_left_swipes(service_id: str):
    targets = {
        "audio-swipe": f"{AUDIO_SWIPE_URL}/api/swipe/reset-left",
        "book-swipe": f"{BOOK_SWIPE_URL}/api/swipe/reset-left",
        "mediathek-swipe": f"{MEDIATHEK_SWIPE_URL}/api/swipes/reset-left",
    }
    url = targets.get(service_id)
    if not url:
        raise HTTPException(status_code=404, detail="Unbekannter Swipe-Dienst.")
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            r = await client.post(url)
            r.raise_for_status()
            data = r.json()
            count = data.get("removed", data.get("cleared", 0))
            return {"ok": True, "service": service_id, "removed": count}
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"{service_id} nicht erreichbar: {exc}")


@app.post("/api/metube/add")
async def metube_add(payload: MeTubeAddPayload):
    url = payload.url.strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Bitte eine gültige http(s)-URL eingeben.")
    folder = Path(payload.folder).name.strip() if payload.folder.strip() else ""
    if folder.startswith("."):
        folder = ""
    if payload.audio_only:
        if not folder:
            folder = sorter.YOUTUBE_AUDIO_CATEGORY
        body: Dict[str, Any] = {
            "url": url,
            "download_type": "audio",
            "format": "m4a",
            "quality": "best",
            "audio_tags": "with_cover",
        }
    else:
        body = {
            "url": url,
            "download_type": "video",
            "codec": "auto",
            "format": "any",
            "quality": "best",
        }
    if folder:
        body["folder"] = folder
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            r = await client.post(f"{METUBE_URL}/add", json=body)
            r.raise_for_status()
            data = r.json()
            if data.get("status") != "ok":
                raise HTTPException(status_code=400, detail=data.get("msg") or "MeTube hat die URL abgelehnt.")
            return {"ok": True, "folder": folder}
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"MeTube nicht erreichbar: {exc}")


@app.post("/api/metube/clear")
async def metube_clear():
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            r = await client.post(f"{METUBE_URL}/clear")
            r.raise_for_status()
            return {"ok": True}
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"MeTube nicht erreichbar: {exc}")


# Drag & drop upload
UPLOAD_TARGETS = {
    **dict.fromkeys([".epub", ".pdf", ".cbz", ".cbr", ".mobi"], "Buecher"),
    **dict.fromkeys([".mp4", ".mkv", ".webm", ".m4v", ".mov"], "YouTube"),
    **dict.fromkeys([".mp3", ".m4a", ".m4b", ".opus", ".ogg", ".flac", ".aac", ".wav"], "AUDIO"),
}


@app.put("/api/upload")
async def upload(request: Request, name: str, folder: Optional[str] = Query(default=None)):
    fname = Path(name).name.strip()
    ext = Path(fname).suffix.lower()
    base_target = UPLOAD_TARGETS.get(ext)
    if not fname or fname.startswith(".") or not base_target:
        raise HTTPException(415, f"Dateityp nicht unterstützt: {fname or name}")

    cfg = load_hub_settings()
    if base_target == "AUDIO":
        if folder in ("Hoerbuecher", "Podcasts"):
            target_folder = folder
        else:
            target_folder = cfg.get("upload_audio_target", "Hoerbuecher")
        dest_dir = MEDIA_ROOT / target_folder
        display_target = target_folder
    elif base_target == "YouTube" and folder and folder not in ("auto", "YouTube"):
        sub = Path(folder).name.strip()
        if sub.startswith("."):
            raise HTTPException(400, "Ungültiger Zielordner.")
        dest_dir = MEDIA_ROOT / "YouTube" / sub
        display_target = f"YouTube/{sub}"
    else:
        dest_dir = MEDIA_ROOT / base_target
        display_target = base_target

    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = MEDIA_ROOT / ".uploads"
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

    sorted_into = display_target
    if cfg.get("auto_sort_on_upload", True):
        if base_target == "Buecher" and cfg.get("auto_sort_books", True) and ext in sorter.BOOK_EXTS:
            await asyncio.to_thread(sorter.sort_new_books, MEDIA_ROOT, 0)
            sorted_into = "Bücher (sortiert)"
        elif base_target == "YouTube" and (not folder or folder == "auto") and cfg.get("auto_sort_videos", True):
            cat = sorter.classify_video(dest.stem)
            await asyncio.to_thread(sorter.sort_new_youtube_videos, MEDIA_ROOT, 0)
            sorted_into = f"Videos/{cat}"

    return {"ok": True, "folder": sorted_into, "name": dest.name}
