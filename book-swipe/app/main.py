import os
import shutil
import time
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db
from .discovery import (
    BOOKS_ROOT,
    USER_AGENT,
    discover_books,
    inspect_book_preview,
    safe_name,
    scan_existing_book_titles,
)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

db.init_db()
app = FastAPI(title="BookSwipe", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class BookSwipePayload(BaseModel):
    book_id: str
    action: str  # "left" | "right"
    title: str = ""
    author: str = ""
    artwork: str = ""
    language: str = "en"
    epub_url: str = ""
    source_url: str = ""


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/health")
async def health():
    return {"ok": True, "ts": time.time()}


@app.get("/api/status")
async def status():
    swipes = db.get_swiped_ids()
    downloads = db.list_downloaded_books()
    _, owned_count = scan_existing_book_titles()
    return {
        "ok": True,
        "books_root_exists": BOOKS_ROOT.exists(),
        "kavita_library_count": owned_count,
        "downloaded_via_bookswipe": len(downloads),
        "swiped_left_count": sum(1 for v in swipes.values() if v == "left"),
    }


@app.get("/api/discover")
async def discover(
    language: str = Query("all", pattern="^(all|de|en)$"),
    genre: str = Query("all"),
    q: str = Query(""),
    limit: int = Query(24, ge=1, le=50),
):
    swiped = set(db.get_swiped_ids().keys())
    downloaded = {b["book_id"] for b in db.list_downloaded_books()}
    return await discover_books(
        language=language,
        genre=genre,
        query=q,
        exclude_ids=swiped | downloaded,
        limit=limit,
    )


@app.get("/api/preview")
async def preview(book_id: str = Query(...), text_url: str = Query("")):
    return await inspect_book_preview(book_id, text_url)


@app.post("/api/swipe")
async def swipe(payload: BookSwipePayload):
    if payload.action not in ("left", "right"):
        raise HTTPException(status_code=400, detail="action muss 'left' oder 'right' sein.")

    if payload.action == "left":
        db.record_swipe(
            book_id=payload.book_id,
            action="left",
            title=payload.title,
            author=payload.author,
            artwork=payload.artwork,
            language=payload.language,
        )
        return {"ok": True, "action": "left"}

    if not payload.epub_url or not payload.epub_url.startswith("http"):
        raise HTTPException(status_code=400, detail="Kein gültiger EPUB-Download-Link vorhanden.")

    # Download EPUB directly into ~/Medien/Buecher/<Title> - <Author>/<Title>.epub
    title_clean = safe_name(payload.title, 80)
    author_clean = safe_name(payload.author, 50)
    folder_name = f"{title_clean} - {author_clean}" if author_clean and author_clean != "Unbekannt" else title_clean
    target_dir = BOOKS_ROOT / folder_name
    target_dir.mkdir(parents=True, exist_ok=True)
    target_file = target_dir / f"{title_clean}.epub"
    tmp_file = target_dir / f".{title_clean}.epub.part"

    try:
        async with httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=45.0
        ) as client:
            r = await client.get(payload.epub_url)
            r.raise_for_status()
            content = r.content
            if len(content) < 4096 or not content.startswith(b"PK"):
                raise RuntimeError("Heruntergeladene Datei ist kein gültiges EPUB.")
            tmp_file.write_bytes(content)
            tmp_file.replace(target_file)
    except Exception as exc:
        tmp_file.unlink(missing_ok=True)
        raise HTTPException(status_code=502, detail=f"EPUB-Download fehlgeschlagen: {exc}")

    saved = db.save_downloaded_book(
        book_id=payload.book_id,
        title=payload.title or title_clean,
        author=payload.author,
        artwork=payload.artwork,
        language=payload.language,
        source_url=payload.source_url,
        folder_rel=folder_name,
        file_rel=f"{folder_name}/{title_clean}.epub",
        size_bytes=target_file.stat().st_size,
    )
    db.record_swipe(
        book_id=payload.book_id,
        action="right",
        title=payload.title,
        author=payload.author,
        artwork=payload.artwork,
        language=payload.language,
    )
    return {"ok": True, "action": "right", "book": saved}


@app.post("/api/swipe/undo")
async def undo():
    last = db.get_last_left_swipe()
    if not last:
        raise HTTPException(status_code=404, detail="Kein letzter Links-Swipe zum Zurückholen.")
    db.delete_swipe(last["book_id"])
    return {"ok": True, "restored": last}


@app.post("/api/swipe/reset-left")
async def reset_left():
    return {"ok": True, "removed": db.clear_left_swipes()}


@app.get("/api/books")
async def list_books():
    books = db.list_downloaded_books()
    for b in books:
        fpath = BOOKS_ROOT / b["file_rel"]
        b["exists_on_disk"] = fpath.exists()
    return {"books": books}


@app.delete("/api/books/{book_id:path}")
async def delete_book(book_id: str, delete_file: bool = Query(True)):
    book = db.get_downloaded_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Buch nicht gefunden.")
    if delete_file:
        folder = (BOOKS_ROOT / book["folder_rel"]).resolve()
        root = BOOKS_ROOT.resolve()
        if str(folder).startswith(str(root) + os.sep) and folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
    db.remove_downloaded_book(book_id)
    return {"ok": True}
