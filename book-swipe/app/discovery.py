import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import httpx

USER_AGENT = "BookSwipe/1.0 (+http://localhost:8084)"
BOOKS_ROOT = Path(os.environ.get("BOOKS_ROOT", "/books"))
BOOK_EXTS = {".epub", ".pdf", ".cbz", ".cbr", ".mobi"}
BOOK_CODE_RE = re.compile(r"\[((?:pg|bk)-\d+|[A-Za-z0-9_-]{6,32})\]", re.I)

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


def strip_book_code(text: str) -> str:
    return re.sub(r"\s*\[(?:pg-\d+|bk-[a-z0-9]+|[A-Za-z0-9_-]{6,32})\]\s*$", "", text or "", flags=re.I).strip()


def book_code_from_id(book_id: str) -> str:
    raw = (book_id or "").strip()
    m = re.match(r"^(?:gutenberg:|pg-)(\d+)$", raw, flags=re.I)
    if m:
        return f"pg-{m.group(1)}"
    if re.match(r"^(?:pg|bk)-[a-z0-9]+$", raw, flags=re.I):
        return raw.lower()
    digest = hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()[:10]
    return f"bk-{digest}"


def norm_title(text: str) -> str:
    s = strip_book_code(text or "").lower()
    s = re.sub(r"[^a-z0-9äöüß]+", " ", s).strip()
    return s


def primary_title(text: str) -> str:
    """Title before subtitle punctuation (:, ;, —, –) for gentle duplicate matching."""
    cleaned = strip_book_code(text or "")
    head = re.split(r"\s*[:;—–]\s*", cleaned, maxsplit=1)[0]
    return norm_title(head)


def author_surname(author: str) -> str:
    parts = [p for p in re.split(r"[^a-z0-9äöüß]+", (author or "").lower()) if len(p) >= 3]
    return parts[-1] if parts else ""


def _archive_path() -> Path:
    return BOOKS_ROOT / ".downloaded-ids.txt"


def _meta_path() -> Path:
    return BOOKS_ROOT / ".books-meta.json"


def record_downloaded_book_id(book_id: str, title: str, author: str = "") -> str:
    """Persistently records a book code in ~/Medien/Buecher/.downloaded-ids.txt (never cleared)."""
    code = book_code_from_id(book_id)
    if not BOOKS_ROOT.exists():
        return code
    path = _archive_path()
    existing: Set[str] = set()
    try:
        if path.exists():
            for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                cid = line.split("\t", 1)[0].strip().lower()
                if cid:
                    existing.add(cid)
        if code.lower() not in existing:
            clean_title = (title or "").replace("\t", " ").replace("\n", " ").strip()
            clean_author = (author or "").replace("\t", " ").replace("\n", " ").strip()
            with path.open("a", encoding="utf-8") as fh:
                fh.write(f"{code}\t{clean_title}\t{clean_author}\n")
    except OSError:
        pass
    return code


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


def _extract_codes(text: str) -> Set[str]:
    found: Set[str] = set()
    for m in BOOK_CODE_RE.finditer(text or ""):
        c = m.group(1).lower()
        found.add(c)
        if c.startswith("pg-"):
            found.add(f"gutenberg:{c[3:]}")
    return found


def scan_existing_books() -> Tuple[Set[str], Set[str], Set[Tuple[str, str]], int]:
    """Recursively scans BOOKS_ROOT, .books-meta.json, and .downloaded-ids.txt.

    Returns (owned_codes, owned_titles, owned_title_author_pairs, disk_book_count).
    """
    owned_codes: Set[str] = set()
    owned_titles: Set[str] = set()
    owned_pairs: Set[Tuple[str, str]] = set()
    book_count = 0

    if not BOOKS_ROOT.exists():
        return owned_codes, owned_titles, owned_pairs, 0

    def _add_title(title_str: str, author_str: str = "") -> None:
        nt = norm_title(title_str)
        if nt:
            owned_titles.add(nt)
        pt = primary_title(title_str)
        sn = author_surname(author_str)
        if pt and sn:
            owned_pairs.add((pt, sn))
        elif pt and len(pt) >= 12:
            owned_titles.add(pt)

    # 1) Recursive disk scan across all genre subfolders
    try:
        for root, dirs, files in os.walk(BOOKS_ROOT):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            root_path = Path(root)
            for fn in files:
                if fn.startswith(".") or ".syncthing." in fn or fn.endswith(".part"):
                    continue
                f = root_path / fn
                if f.suffix.lower() not in BOOK_EXTS:
                    continue
                book_count += 1
                stem = f.stem
                owned_codes |= _extract_codes(stem)
                parent_name = root_path.name if root_path != BOOKS_ROOT else ""
                owned_codes |= _extract_codes(parent_name)

                author_guess = ""
                if " - " in parent_name:
                    p_title, p_author = strip_book_code(parent_name).rsplit(" - ", 1)
                    author_guess = p_author.strip()
                    _add_title(p_title, author_guess)
                if " - " in stem:
                    f_title, f_author = strip_book_code(stem).rsplit(" - ", 1)
                    _add_title(f_title, f_author.strip())
                else:
                    _add_title(stem, author_guess)
    except OSError:
        pass

    # 2) .books-meta.json (written by auto-sort-media.py with Gutenberg IDs from OPF)
    meta_file = _meta_path()
    if meta_file.exists():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            for rel, entry in meta.items():
                if not isinstance(entry, dict):
                    continue
                raw_id = str(entry.get("id") or entry.get("book_id") or "").strip()
                if raw_id:
                    c = book_code_from_id(raw_id)
                    owned_codes.add(c)
                    if c.startswith("pg-"):
                        owned_codes.add(f"gutenberg:{c[3:]}")
                owned_codes |= _extract_codes(rel)
        except Exception:
            pass

    # 3) Permanent .downloaded-ids.txt archive (remembers books even after reading & deleting)
    arch = _archive_path()
    if arch.exists():
        try:
            for line in arch.read_text(encoding="utf-8", errors="ignore").splitlines():
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                parts = s.split("\t")
                raw_code = parts[0].strip().lower()
                if raw_code:
                    owned_codes.add(raw_code)
                    if raw_code.startswith("pg-"):
                        owned_codes.add(f"gutenberg:{raw_code[3:]}")
                    elif raw_code.startswith("gutenberg:"):
                        owned_codes.add(f"pg-{raw_code.split(':', 1)[1]}")
                if len(parts) >= 2 and parts[1].strip():
                    _add_title(parts[1].strip(), parts[2].strip() if len(parts) >= 3 else "")
        except OSError:
            pass

    return owned_codes, owned_titles, owned_pairs, book_count


def scan_existing_book_titles() -> Tuple[Set[str], int]:
    _, owned_titles, _, count = scan_existing_books()
    return owned_titles, count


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
        "code": f"pg-{gid}",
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


def _is_owned_book(
    b: Dict[str, Any],
    owned_codes: Set[str],
    owned_titles: Set[str],
    owned_pairs: Set[Tuple[str, str]],
) -> bool:
    code = (b.get("code") or book_code_from_id(b.get("book_id") or "")).lower()
    if code in owned_codes or (b.get("book_id") or "").lower() in owned_codes:
        return True
    nt = norm_title(b.get("title") or "")
    if nt and nt in owned_titles:
        return True
    pt = primary_title(b.get("title") or "")
    sn = author_surname(b.get("author") or "")
    if pt and sn and (pt, sn) in owned_pairs:
        return True
    if pt and len(pt) >= 12 and pt in owned_titles:
        return True
    return False


async def _discover_single_lang(
    client: httpx.AsyncClient,
    lang: str,
    genre: str,
    query: str,
    owned_codes: Set[str],
    owned_titles: Set[str],
    owned_pairs: Set[Tuple[str, str]],
    excl: Set[str],
    target_count: int,
) -> Tuple[List[Dict[str, Any]], int]:
    params: Dict[str, str] = {"languages": lang, "sort": "popular"}
    topic = TOPIC_MAP.get(genre, "")
    if topic:
        params["topic"] = topic
    if query.strip():
        params["search"] = query.strip()

    # For EN popular without search/topic, user already owns many top books -> scan deeper pages too
    url: Optional[str] = str(httpx.URL("https://gutendex.com/books/", params=params))
    fresh: List[Dict[str, Any]] = []
    skipped_owned = 0
    pages_fetched = 0
    max_pages = 8

    while url and len(fresh) < target_count and pages_fetched < max_pages:
        try:
            page_books, next_url = await _fetch_gutendex_page(client, url)
        except Exception:
            break
        pages_fetched += 1
        for b in page_books:
            if b["book_id"] in excl or b.get("code") in excl:
                continue
            if _is_owned_book(b, owned_codes, owned_titles, owned_pairs):
                skipped_owned += 1
                continue
            fresh.append(b)
            excl.add(b["book_id"])
            if b.get("code"):
                excl.add(b["code"])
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
    owned_codes, owned_titles, owned_pairs, owned_count = scan_existing_books()

    async with httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT}, follow_redirects=True
    ) as client:
        if language == "all":
            import asyncio
            half = max(12, limit // 2)
            (de_books, de_skip), (en_books, en_skip) = await asyncio.gather(
                _discover_single_lang(client, "de", genre, query, owned_codes, owned_titles, owned_pairs, set(excl), half),
                _discover_single_lang(client, "en", genre, query, owned_codes, owned_titles, owned_pairs, set(excl), half),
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
                client, language, genre, query, owned_codes, owned_titles, owned_pairs, excl, limit
            )

    return {
        "books": fresh[:limit],
        "count": min(len(fresh), limit),
        "owned_library_count": owned_count,
        "archive_count": len({c for c in owned_codes if not c.startswith("gutenberg:")}),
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
                if total_bytes <= 32768:
                    try:
                        h = await client.head(text_url, headers={"User-Agent": USER_AGENT})
                        cl = h.headers.get("content-length")
                        if cl and cl.isdigit() and int(cl) > total_bytes:
                            total_bytes = int(cl)
                    except Exception:
                        pass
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
