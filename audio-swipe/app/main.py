import asyncio
import os
import shutil
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db
from .discovery import discover_cards, inspect_feed_preview
from .worker import (
    AUDIOBOOKS_DIR,
    PODCASTS_DIR,
    count_all_local_audio,
    delete_local_episode,
    get_active_downloads,
    get_active_downloads_count,
    get_active_downloads_for_feed,
    list_local_audio_files,
    pull_next_for_feed,
    resolve_show_dir,
    run_worker_cycle,
    subscribe_and_download,
)

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")
_bg_task: Optional[asyncio.Task] = None


async def _worker_loop() -> None:
    await asyncio.sleep(15)
    while True:
        try:
            await run_worker_cycle(manual=False)
        except Exception as exc:
            db.log_activity("worker_error", f"Hintergrund-Worker Fehler: {exc}", level="error")
        try:
            interval = max(1, int(db.get_settings().get("worker_interval_minutes", "10")))
        except Exception:
            interval = 10
        await asyncio.sleep(interval * 60)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _bg_task
    db.init_db()
    _bg_task = asyncio.create_task(_worker_loop())
    try:
        yield
    finally:
        if _bg_task:
            _bg_task.cancel()
            try:
                await _bg_task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="AudioSwipe", version="2.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# ---------- Pydantic Models ----------


class SwipePayload(BaseModel):
    feed_url: str
    action: str  # "left" | "right"
    mode: str = "series"  # "series" | "latest"
    title: str = ""
    author: str = ""
    artwork: str = ""
    language: str = "de"
    category: str = "hoerspiel"
    source: str = ""


class AddRssPayload(BaseModel):
    feed_url: str
    mode: str = "series"
    category: str = "podcast"
    auto_next: bool = True
    keep_ahead: Optional[int] = None


class FeedUpdatePayload(BaseModel):
    mode: Optional[str] = None
    auto_next: Optional[bool] = None
    keep_ahead: Optional[int] = None


class SettingsUpdatePayload(BaseModel):
    default_auto_next: Optional[bool] = None
    default_keep_ahead: Optional[int] = None
    worker_interval_minutes: Optional[int] = None


# ---------- Routes ----------


@app.get("/")
async def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.get("/api/health")
async def health():
    return {"ok": True, "ts": time.time()}


@app.get("/api/status")
async def status():
    s = db.get_settings()
    swipes = db.get_swiped_urls()
    feeds = db.list_tracked_feeds()
    counts = await asyncio.to_thread(count_all_local_audio)
    return {
        "ok": True,
        "ready": PODCASTS_DIR.exists() and AUDIOBOOKS_DIR.exists(),
        "tracked_count": len(feeds),
        "swiped_left_count": sum(1 for v in swipes.values() if v == "left"),
        "active_downloads": get_active_downloads_count(),
        "downloads": get_active_downloads(),
        "recent": db.recent_downloads(),
        **counts,
        "settings": {
            "default_auto_next": s.get("default_auto_next", "1") == "1",
            "default_keep_ahead": int(s.get("default_keep_ahead", "2")),
            "worker_interval_minutes": int(s.get("worker_interval_minutes", "10")),
        },
    }


@app.get("/api/discover")
async def discover(
    language: str = Query("all", pattern="^(all|de|en)$"),
    category: str = Query("all", pattern="^(all|hoerspiel|podcast|hoerbuch)$"),
    genre: str = Query("all"),
    q: str = Query(""),
    limit: int = Query(36, ge=1, le=80),
):
    swiped = set(db.get_swiped_urls().keys())
    tracked_feeds = db.list_tracked_feeds()
    tracked = {f["feed_url"] for f in tracked_feeds}
    tracked_titles = {f.get("title") or "" for f in tracked_feeds}
    cards = await discover_cards(
        language=language,
        category=category,
        genre=genre,
        query=q,
        exclude_urls=swiped | tracked,
        exclude_titles=tracked_titles,
        limit=limit,
    )
    return {"cards": cards, "count": len(cards)}


@app.get("/api/preview")
async def preview_feed(feed_url: str = Query(..., min_length=8)):
    try:
        return await inspect_feed_preview(feed_url)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Feed konnte nicht geladen werden: {exc}")


@app.post("/api/swipe")
async def swipe(payload: SwipePayload):
    if payload.action not in ("left", "right"):
        raise HTTPException(status_code=400, detail="action muss 'left' oder 'right' sein.")

    if payload.action == "left":
        db.record_swipe(
            feed_url=payload.feed_url,
            action="left",
            title=payload.title,
            author=payload.author,
            artwork=payload.artwork,
            language=payload.language,
            category=payload.category,
            source=payload.source,
        )
        return {"ok": True, "action": "left"}

    s = db.get_settings()
    try:
        res = await subscribe_and_download(
            feed_url=payload.feed_url,
            title=payload.title,
            author=payload.author,
            artwork=payload.artwork,
            language=payload.language,
            category=payload.category,
            mode=payload.mode if payload.mode in ("series", "latest") else "series",
            auto_next=1 if s.get("default_auto_next", "1") == "1" else 0,
            keep_ahead=int(s.get("default_keep_ahead", "2")),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    db.record_swipe(
        feed_url=payload.feed_url,
        action="right",
        title=payload.title,
        author=payload.author,
        artwork=payload.artwork,
        language=payload.language,
        category=payload.category,
        source=payload.source,
    )
    return {"ok": True, "action": "right", **res}


@app.post("/api/swipe/undo")
async def swipe_undo():
    last = db.get_last_swipe()
    if not last or last.get("action") != "left":
        raise HTTPException(status_code=404, detail="Kein letzter Links-Swipe zum Rückgängigmachen.")
    db.delete_swipe(last["feed_url"])
    return {"ok": True, "restored": last}


@app.post("/api/swipe/reset-left")
async def swipe_reset_left():
    removed = db.clear_left_swipes()
    return {"ok": True, "removed": removed}


@app.post("/api/feeds/add-rss")
async def add_rss(payload: AddRssPayload):
    url = payload.feed_url.strip()
    if not url.startswith("http"):
        raise HTTPException(status_code=400, detail="Bitte eine gültige http(s) RSS-URL eingeben.")
    s = db.get_settings()
    default_ka = int(s.get("default_keep_ahead", "2"))
    try:
        res = await subscribe_and_download(
            feed_url=url,
            category=payload.category if payload.category in ("hoerspiel", "podcast", "hoerbuch") else "podcast",
            mode=payload.mode if payload.mode in ("series", "latest", "manual") else "series",
            auto_next=1 if payload.auto_next else 0,
            keep_ahead=max(1, payload.keep_ahead if payload.keep_ahead is not None else default_ka),
        )
        db.record_swipe(feed_url=url, action="right", title=res["tracked"]["title"])
        return {"ok": True, **res}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/feeds")
async def list_feeds():
    feeds = db.list_tracked_feeds()
    enriched = []
    for f in feeds:
        hist = db.get_episode_history(f["feed_url"])
        _, show_dir, folder_rel = resolve_show_dir(
            f["title"], f.get("category", "podcast"), f.get("folder_rel", "")
        )
        local_files = await asyncio.to_thread(list_local_audio_files, show_dir)
        title_by_file = {
            h.get("file_name"): h.get("title")
            for h in hist.values()
            if h.get("file_name")
        }
        live_eps = [
            {
                "file_name": lf["file_name"],
                "title": title_by_file.get(lf["file_name"]) or lf["title"],
                "size_bytes": lf["size_bytes"],
                "status": "ready",
            }
            for lf in local_files
        ]
        for dl in get_active_downloads_for_feed(f["feed_url"]):
            live_eps.append(
                {
                    "file_name": "",
                    "title": dl["title"],
                    "size_bytes": 0,
                    "status": "downloading",
                }
            )

        enriched.append(
            {
                **f,
                "folder_rel": folder_rel,
                "live_episodes": live_eps,
                "history_deleted_count": sum(1 for h in hist.values() if h["status"] == "deleted"),
                "history_total_count": len(hist),
            }
        )
    return {"feeds": enriched}


@app.patch("/api/feeds/{feed_id}")
async def patch_feed(feed_id: int, payload: FeedUpdatePayload):
    updates: Dict[str, Any] = {}
    if payload.mode in ("series", "latest", "manual"):
        updates["mode"] = payload.mode
    if payload.auto_next is not None:
        updates["auto_next"] = 1 if payload.auto_next else 0
    if payload.keep_ahead is not None:
        updates["keep_ahead"] = max(1, min(10, payload.keep_ahead))

    updated = db.update_tracked_feed(feed_id, updates)
    if not updated:
        raise HTTPException(status_code=404, detail="Feed nicht gefunden.")
    return {"ok": True, "feed": updated}


@app.post("/api/feeds/{feed_id}/next")
async def manual_next(feed_id: int):
    try:
        return await pull_next_for_feed(feed_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/feeds/{feed_id}/files/{file_name}")
async def delete_feed_file(feed_id: int, file_name: str):
    try:
        return delete_local_episode(feed_id, file_name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.delete("/api/feeds/{feed_id}")
async def remove_tracked_feed(feed_id: int, delete_files: bool = Query(False)):
    feed = db.get_tracked_feed(feed_id)
    if not feed:
        raise HTTPException(status_code=404, detail="Feed nicht gefunden.")
    if delete_files:
        _, show_dir, _ = resolve_show_dir(
            feed["title"], feed.get("category", "podcast"), feed.get("folder_rel", "")
        )
        if show_dir.exists() and show_dir.is_dir():
            shutil.rmtree(show_dir, ignore_errors=True)
    db.delete_tracked_feed(feed_id)
    db.log_activity(
        "untrack",
        f"Serie entfernt{' (inkl. lokaler Dateien)' if delete_files else ' (Dateien behalten)'}: {feed['title']}",
        feed_title=feed["title"],
    )
    return {"ok": True}


@app.post("/api/worker/run")
async def trigger_worker():
    return await run_worker_cycle(manual=True)


@app.get("/api/activity")
async def activity(limit: int = Query(80, ge=1, le=200)):
    return {"items": db.list_activity(limit=limit)}


@app.patch("/api/settings")
async def patch_settings(payload: SettingsUpdatePayload):
    updates: Dict[str, Any] = {}
    if payload.default_auto_next is not None:
        updates["default_auto_next"] = "1" if payload.default_auto_next else "0"
    if payload.default_keep_ahead is not None:
        updates["default_keep_ahead"] = str(max(1, min(10, payload.default_keep_ahead)))
    if payload.worker_interval_minutes is not None:
        updates["worker_interval_minutes"] = str(max(1, min(1440, payload.worker_interval_minutes)))
    db.update_settings(updates)
    return {"ok": True, "settings": db.get_settings()}
