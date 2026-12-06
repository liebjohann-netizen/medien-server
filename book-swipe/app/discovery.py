import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import httpx

USER_AGENT = "BookSwipe/1.0 (+http://localhost:8084)"
BOOKS_ROOT = Path(os.environ.get("BOOKS_ROOT", "/books"))

_PAGE_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]], Optional[str]]] = {}
_PREVIEW_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
CACHE_TTL = 900

TOPIC_MAP: Dict[str, str] = {
    "all": "",
    "scifi": "science fiction",
    "krimi": "detective",
    "fantasy": "fantasy",
    "horror": "horror",
    "abenteuer": "adventure",
    "philosophie": "philosophy",
    "geschichte": "history",
    "psychologie": "psychology",
    "klassiker": "bestsellers",
}


def norm_title(text: str) -> str:
    s = (text or "").lower()
    s = re.sub(r"[^a-z0-9äöüß]+", " ", s).strip()
    return s


def format_author(authors: List[Dict[str, Any]]) -> str:
    names = []
    for a in authors or []:
        raw = (a.get("name") or "").strip()
        if not raw:
            continue
        if "," in raw:
            parts = [p.strip() for p in raw.split(",", 1)]
            raw = f"{parts[1]} {parts[0]}".strip()
        names.append(raw)
    return ", ".join(names[:2]) or "Unbekannt"


def safe_name(text: str, max_len: int = 85) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "", text or "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip(". ")
    return (cleaned[:max_len] or "Book").strip()


def scan_existing_book_titles() -> Tuple[Set[str], int]:
    owned: Set[str] = set()
    book_count = 0
    if not BOOKS_ROOT.exists():
        return owned, 0
    try:
        for entry in BOOKS_ROOT.iterdir():
            name = entry.stem if entry.is_file() else entry.name
            if not name or name.startswith("."):
                continue
            book_count += 1
            owned.add(norm_title(name))
            if " - " in name:
                title_part = name.split(" - ", 1)[0]
                owned.add(norm_title(title_part))
    except OSError:
        pass
    return owned, book_count


def _pick_epub_url(formats: Dict[str, str]) -> str:
    for key in ("application/epub+zip",):
        if formats.get(key):
            return formats[key]
    for k, v in formats.items():
        if "epub" in k.lower() and v:
            return v
    return ""


def _pick_text_url(formats: Dict[str, str]) -> str:
    for k in ("text/plain; charset=utf-8", "text/plain; charset=us-ascii", "text/plain"):
        if formats.get(k):
            return formats[k]
    for k, v in formats.items():
        if k.lower().startswith("text/plain") and v:
            return v
    return ""


def _clean_summary(raw_summaries: List[str]) -> str:
    if not raw_summaries:
        return ""
    s = raw_summaries[0] or ""
    s = re.sub(r"\s*\(This is an automatically generated summary\.?\)\s*$", "", s, flags=re.I)
    return s.strip()[:520]


def _parse_book(b: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    formats = b.get("formats") or {}
    epub_url = _pick_epub_url(formats)
    if not epub_url:
        return None
    gid = str(b.get("id"))
    langs = b.get("languages") or ["en"]
    lang = "de" if "de" in langs else ("en" if "en" in langs else langs[0])
    title = (b.get("title") or "Unbekannt").strip()
    author = format_author(b.get("authors") or [])
    subjects = [s.split("--")[0].strip() for s in (b.get("subjects") or [])[:4]]
    genre = subjects[0] if subjects else "Literatur"
    return {
        "book_id": f"gutenberg:{gid}",
        "gutenberg_id": int(gid),
        "title": title,
        "author": author,
        "artwork": formats.get("image/jpeg") or "",
        "language": lang,
        "genre": genre,
        "subjects": subjects,
        "summary": _clean_summary(b.get("summaries") or []),
        "download_count": int(b.get("download_count") or 0),
        "epub_url": epub_url,
        "text_url": _pick_text_url(formats),
        "html_url": formats.get("text/html") or "",
        "source_url": f"https://www.gutenberg.org/ebooks/{gid}",
        "source": "Project Gutenberg (Gratis · EPUB)",
    }


async def _fetch_gutendex_page(
    client: httpx.AsyncClient, url: str
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    now = time.time()
    cached = _PAGE_CACHE.get(url)
    if cached and (now - cached[0]) < CACHE_TTL:
        return cached[1], cached[2]

    r = await client.get(url, timeout=18.0)
    r.raise_for_status()
    data = r.json()
    books = []
    for raw in data.get("results") or []:
        parsed = _parse_book(raw)
        if parsed:
            books.append(parsed)
    next_url = data.get("next")
    _PAGE_CACHE[url] = (now, books, next_url)
    return books, next_url


async def _discover_single_lang(
    client: httpx.AsyncClient,
    lang: str,
    genre: str,
    query: str,
    owned_titles: Set[str],
    excl: Set[str],
    target_count: int,
) -> Tuple[List[Dict[str, Any]], int]:
    params: Dict[str, str] = {"languages": lang, "sort": "popular"}
    topic = TOPIC_MAP.get(genre, "")
    if topic:
        params["topic"] = topic
    if query.strip():
        params["search"] = query.strip()

    # For EN popular without search/topic, user already owns many top books -> start on page 1..5
    url: Optional[str] = str(httpx.URL("https://gutendex.com/books/", params=params))
    fresh: List[Dict[str, Any]] = []
    skipped_owned = 0
    pages_fetched = 0
    max_pages = 5

    while url and len(fresh) < target_count and pages_fetched < max_pages:
        try:
            page_books, next_url = await _fetch_gutendex_page(client, url)
        except Exception:
            break
        pages_fetched += 1
        for b in page_books:
            if b["book_id"] in excl:
                continue
            if norm_title(b["title"]) in owned_titles:
                skipped_owned += 1
                continue
            fresh.append(b)
            excl.add(b["book_id"])
            if len(fresh) >= target_count:
                break
        url = next_url
    return fresh, skipped_owned


async def discover_books(
    language: str = "all",
    genre: str = "all",
    query: str = "",
    exclude_ids: Optional[Set[str]] = None,
    limit: int = 24,
) -> Dict[str, Any]:
    excl = set(exclude_ids or set())
    owned_titles, owned_count = scan_existing_book_titles()

    async with httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT}, follow_redirects=True
    ) as client:
        if language == "all":
            import asyncio
            half = max(12, limit // 2)
            (de_books, de_skip), (en_books, en_skip) = await asyncio.gather(
                _discover_single_lang(client, "de", genre, query, owned_titles, set(excl), half),
                _discover_single_lang(client, "en", genre, query, owned_titles, set(excl), half),
            )
            # Interleave DE and EN nicely
            fresh: List[Dict[str, Any]] = []
            seen: Set[str] = set()
            for i in range(max(len(de_books), len(en_books))):
                for bucket in (de_books, en_books):
                    if i < len(bucket) and bucket[i]["book_id"] not in seen:
                        fresh.append(bucket[i])
                        seen.add(bucket[i]["book_id"])
            skipped_owned = de_skip + en_skip
        else:
            fresh, skipped_owned = await _discover_single_lang(
                client, language, genre, query, owned_titles, excl, limit
            )

    return {
        "books": fresh[:limit],
        "count": min(len(fresh), limit),
        "owned_library_count": owned_count,
        "skipped_owned": skipped_owned,
    }


def _extract_opening_excerpt(raw_text: str) -> str:
    if not raw_text:
        return ""
    text = raw_text.replace("\r\n", "\n")
    m = re.search(r"\*\*\*\s*START OF (?:THE|THIS) PROJECT GUTENBERG EBOOK.*?\*\*\*", text, flags=re.I | re.S)
    if m:
        text = text[m.end():]
    # Split into paragraphs and skip tiny title/TOC lines
    paras = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", text)]
    good = [
        p for p in paras
        if len(p) >= 65
        and not p.lower().startswith(("produced by", "transcriber", "contents", "chapter ", "kapitel ", "illustration"))
    ]
    if not good:
        good = [p for p in paras if len(p) >= 30]
    excerpt = "\n\n".join(good[:3])
    return excerpt[:900]


async def inspect_book_preview(book_id: str, text_url: str) -> Dict[str, Any]:
    now = time.time()
    cached = _PREVIEW_CACHE.get(book_id)
    if cached and (now - cached[0]) < CACHE_TTL:
        return cached[1]

    total_bytes = 0
    excerpt = ""
    if text_url:
        try:
            async with httpx.AsyncClient(
                headers={"User-Agent": USER_AGENT, "Range": "bytes=0-32767"},
                follow_redirects=True,
                timeout=14.0,
            ) as client:
                r = await client.get(text_url)
                if r.status_code in (200, 206):
                    cr = r.headers.get("content-range") or ""
                    m = re.search(r"/(\d+)$", cr)
                    if m:
                        total_bytes = int(m.group(1))
                    else:
                        cl = r.headers.get("content-length")
                        total_bytes = int(cl) if (cl and cl.isdigit()) else len(r.content)
                    excerpt = _extract_opening_excerpt(r.content.decode("utf-8", errors="replace"))
        except Exception:
            pass

    # Rough clean estimate: ~1800 bytes per paperback page, ~50 pages/hour reading speed
    est_pages = max(10, round(total_bytes / 1800)) if total_bytes > 10000 else 0
    est_minutes = round((est_pages / 45.0) * 60) if est_pages else 0
    if est_minutes >= 60:
        hrs, mins = divmod(est_minutes, 60)
        read_time = f"ca. {hrs} Std. {mins:02d} Min." if mins >= 10 else f"ca. {hrs} Std."
    elif est_minutes > 0:
        read_time = f"ca. {est_minutes} Min."
    else:
        read_time = ""

    result = {
        "book_id": book_id,
        "text_bytes": total_bytes,
        "est_pages": est_pages,
        "read_time_text": read_time,
        "excerpt": excerpt,
    }
    _PREVIEW_CACHE[book_id] = (now, result)
    return result
