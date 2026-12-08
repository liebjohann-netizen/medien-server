import asyncio
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db
from .discovery import (
    USER_AGENT,
    VIDEOS_ROOT,
    classify_video_category,
    discover_items,
    fetch_og_image,
    mediathek_code,
    record_downloaded_mediathek_id,
    safe_name,
    scan_existing_videos,
)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

_download_queue: asyncio.Queue[str] = asyncio.Queue()
_worker_task: Optional[asyncio.Task] = None


async def _download_thumbnail(thumb_url: str, target_mp4: Path) -> None:
    jpg_path = target_mp4.with_suffix(".jpg")
    if thumb_url and thumb_url.startswith("http"):
        try:
            async with httpx.AsyncClient(
                headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=True, timeout=12.0
            ) as client:
                r = await client.get(thumb_url)
                if r.status_code == 200 and len(r.content) > 2048:
                    jpg_path.write_bytes(r.content)
                    return
        except Exception:
            pass
    # Fallback: extract crisp frame at 15s using ffmpeg
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-y",
            "-ss",
            "00:00:15",
            "-i",
            str(target_mp4),
            "-vframes",
            "1",
            "-q:v",
            "3",
            str(jpg_path),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=20.0)
    except Exception:
        pass


# Live-Fortschritt pro laufendem Download (item_id -> done/total), für Cockpit-Balken
_progress: dict = {}


async def _process_one_download(item_id: str) -> None:
    row = db.get_download(item_id)
    if not row:
        return
    video_url = row.get("video_url") or ""
    if not video_url.startswith("http"):
        db.update_download_status(item_id, "failed", error="Keine gültige Video-URL.")
        return

    db.update_download_status(item_id, "downloading")
    category = classify_video_category(
        row.get("title") or "",
        row.get("topic") or "",
    )
    target_dir = VIDEOS_ROOT / category
    target_dir.mkdir(parents=True, exist_ok=True)

    title_clean = safe_name(row.get("title") or "Mediathek", 76)
    mt_code = mediathek_code(item_id)
    base_name = f"{title_clean} [{mt_code}]"
    target_file = target_dir / f"{base_name}.mp4"
    tmp_file = target_dir / f".{base_name}.mp4.part"

    # Avoid clobbering an existing file with the exact same name
    counter = 2
    while target_file.exists():
        target_file = target_dir / f"{base_name} ({counter}).mp4"
        tmp_file = target_dir / f".{base_name} ({counter}).mp4.part"
        counter += 1

    _progress[item_id] = {"title": row.get("title") or "Mediathek", "done": 0, "total": 0}
    try:
        is_hls = ".m3u8" in video_url.lower()
        if is_hls:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg",
                "-y",
                "-user_agent",
                USER_AGENT,
                "-i",
                video_url,
                "-progress",
                "pipe:1",
                "-nostats",
                "-c",
                "copy",
                "-bsf:a",
                "aac_adtstoasc",
                "-movflags",
                "+faststart",
                "-f",
                "mp4",
                str(tmp_file),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            # Fortschritt = ffmpeg-Zeitstempel / Sendungsdauer
            duration_us = max(1, int(row.get("duration") or 0)) * 1_000_000

            async def _read_progress() -> None:
                async for line in proc.stdout:
                    key, _, val = line.decode("utf-8", "ignore").strip().partition("=")
                    if key == "out_time_us" and val.isdigit():
                        _progress[item_id]["done"] = int(val)
                        _progress[item_id]["total"] = duration_us

            stderr_task = asyncio.create_task(proc.stderr.read())
            await asyncio.wait_for(asyncio.gather(_read_progress(), proc.wait()), timeout=900.0)
            stderr = await stderr_task
            if proc.returncode != 0 or not tmp_file.exists() or tmp_file.stat().st_size < 16_384:
                err_tail = (stderr or b"").decode("utf-8", "ignore")[-240:].strip()
                raise RuntimeError(f"HLS-Remux fehlgeschlagen: {err_tail or proc.returncode}")
        else:
            async with httpx.AsyncClient(
                headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=httpx.Timeout(30.0, read=120.0)
            ) as client:
                async with client.stream("GET", video_url) as resp:
                    resp.raise_for_status()
                    _progress[item_id]["total"] = int(resp.headers.get("content-length") or 0)
                    with tmp_file.open("wb") as fh:
                        async for chunk in resp.aiter_bytes(chunk_size=131_072):
                            fh.write(chunk)
                            _progress[item_id]["done"] += len(chunk)
            if not tmp_file.exists() or tmp_file.stat().st_size < 16_384:
                raise RuntimeError("Heruntergeladene Datei ist leer oder beschädigt.")

        tmp_file.replace(target_file)

        thumb_url = row.get("thumb_url") or ""
        if not thumb_url and row.get("website_url"):
            thumb_url = await fetch_og_image(row["website_url"])
        await _download_thumbnail(thumb_url, target_file)

        rel = target_file.relative_to(VIDEOS_ROOT).as_posix()
        record_downloaded_mediathek_id(item_id, row.get("title") or title_clean, row.get("channel") or "")
        db.update_download_status(
            item_id,
            status="done",
            file_rel=rel,
            size_bytes=target_file.stat().st_size,
            thumb_url=thumb_url,
        )
    except Exception as exc:
        tmp_file.unlink(missing_ok=True)
        db.update_download_status(item_id, "failed", error=str(exc)[:300])
    finally:
        _progress.pop(item_id, None)


async def _download_worker() -> None:
    while True:
        item_id = await _download_queue.get()
        try:
            await _process_one_download(item_id)
        finally:
            _download_queue.task_done()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _worker_task
    db.init_db()
    # Re-queue any downloads interrupted by a container restart
    for d in db.list_downloads():
        if d["status"] in ("queued", "downloading"):
            db.update_download_status(d["item_id"], "queued")
            await _download_queue.put(d["item_id"])
    _worker_task = asyncio.create_task(_download_worker())
    try:
        yield
    finally:
        if _worker_task:
            _worker_task.cancel()


app = FastAPI(title="MediathekSwipe", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class SwipePayload(BaseModel):
    item_id: str
    action: str  # "left" | "right"
    title: str = ""
    channel: str = ""
    topic: str = ""
    duration: int = 0
    website_url: str = ""
    video_url: str = ""
    thumb_url: str = ""


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/health")
async def health():
    return {"ok": True, "ts": time.time()}


@app.get("/api/status")
async def status():
    swipes = db.get_swiped_ids()
    downloads = db.list_downloads()
    _, _, owned_count = scan_existing_videos()
    active_dl = sum(1 for d in downloads if d["status"] in ("queued", "downloading"))
    return {
        "ok": True,
        "videos_root_exists": VIDEOS_ROOT.exists(),
        "mediathek_count": owned_count,
        "downloaded_count": sum(1 for d in downloads if d["status"] == "done"),
        "active_downloads": active_dl,
        "downloads": [
            {
                "title": d["title"],
                "status": d["status"],
                "done": _progress.get(d["item_id"], {}).get("done", 0),
                "total": _progress.get(d["item_id"], {}).get("total", 0),
            }
            for d in downloads
            if d["status"] in ("queued", "downloading")
        ],
        "recent": [
            {"item_id": d["item_id"], "title": d["title"], "size_bytes": d["size_bytes"], "completed_at": d["completed_at"]}
            for d in downloads
            if d["status"] == "done" and (d["completed_at"] or 0) > time.time() - 30 * 86400
        ],
        "swiped_left_count": sum(1 for v in swipes.values() if v == "left"),
    }


@app.get("/api/discover")
async def discover(
    channel: str = Query("all"),
    topic: str = Query("all"),
    duration: str = Query("all"),
    q: str = Query(""),
    limit: int = Query(24, ge=1, le=50),
):
    swiped = set(db.get_swiped_ids().keys())
    downloaded = {d["item_id"] for d in db.list_downloads()}
    return await discover_items(
        channel=channel,
        topic=topic,
        duration=duration,
        query=q,
        exclude_ids=swiped | downloaded,
        limit=limit,
    )


@app.get("/api/thumb")
async def thumb(url: str = Query(...)):
    img = await fetch_og_image(url)
    return {"thumb_url": img}


@app.post("/api/swipe")
async def swipe(payload: SwipePayload):
    if payload.action not in ("left", "right"):
        raise HTTPException(status_code=400, detail="action muss 'left' oder 'right' sein.")

    if payload.action == "left":
        db.record_swipe(
            item_id=payload.item_id,
            action="left",
            title=payload.title,
            channel=payload.channel,
            topic=payload.topic,
        )
        return {"ok": True, "action": "left"}

    if not payload.video_url or not payload.video_url.startswith("http"):
        raise HTTPException(status_code=400, detail="Kein gültiger Video-Stream vorhanden.")

    saved = db.upsert_download(
        item_id=payload.item_id,
        title=payload.title or "Mediathek",
        channel=payload.channel,
        topic=payload.topic,
        duration=payload.duration,
        website_url=payload.website_url,
        video_url=payload.video_url,
        thumb_url=payload.thumb_url,
        status="queued",
    )
    db.record_swipe(
        item_id=payload.item_id,
        action="right",
        title=payload.title,
        channel=payload.channel,
        topic=payload.topic,
    )
    await _download_queue.put(payload.item_id)
    return {"ok": True, "action": "right", "download": saved}


@app.post("/api/swipe/undo")
async def undo():
    last = db.get_last_left_swipe()
    if not last:
        raise HTTPException(status_code=404, detail="Kein letzter Links-Swipe zum Zurückholen.")
    db.delete_swipe(last["item_id"])
    return {"ok": True, "restored": last}


@app.post("/api/swipes/reset-left")
async def reset_left():
    n = db.clear_left_swipes()
    return {"ok": True, "cleared": n}


@app.get("/api/downloads")
async def downloads():
    return {"downloads": db.list_downloads()}


@app.delete("/api/downloads/{item_id:path}")
async def remove_download(item_id: str):
    row = db.get_download(item_id)
    if not row:
        raise HTTPException(status_code=404, detail="Download nicht gefunden.")
    file_rel = row.get("file_rel") or ""
    if file_rel:
        fpath = (VIDEOS_ROOT / file_rel).resolve()
        if str(fpath).startswith(str(VIDEOS_ROOT.resolve())):
            fpath.unlink(missing_ok=True)
            fpath.with_suffix(".jpg").unlink(missing_ok=True)
    db.delete_download(item_id)
    db.delete_swipe(item_id)
    return {"ok": True}
