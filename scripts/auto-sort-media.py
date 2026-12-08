#!/usr/bin/env python3
"""
Automatically sorts newly added books (~/Medien/Buecher) and loose YouTube videos
(~/Medien/YouTube) into clean thematic genre/category folders, and keeps
~/Medien/Buecher/.books-meta.json up to date for OfflineMedia.
"""

import json
import os
import re
import shutil
import sys
import time
import urllib.request
import zipfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

BUECHER_DIR = Path.home() / "Medien" / "Buecher"
YOUTUBE_DIR = Path.home() / "Medien" / "YouTube"
BOOKS_META_FILE = BUECHER_DIR / ".books-meta.json"
BOOKS_ARCHIVE_FILE = BUECHER_DIR / ".downloaded-ids.txt"
YOUTUBE_ARCHIVE_FILE = YOUTUBE_DIR / ".downloaded-ids.txt"
BOOK_CODE_RE = re.compile(r"\[((?:pg|bk)-[a-z0-9]+)\]", re.I)
HTML_TAG_RE = re.compile(r"<[^>]+>")
HTML_SKIP_RE = re.compile(r"<(?:script|style)[^>]*>.*?</(?:script|style)>", re.I | re.S)

BOOK_GENRES = {
    "Sci-Fi & Utopien",
    "Horror & Mystery",
    "Krimi & Thriller",
    "Fantasy & Mythen",
    "Philosophie",
    "Psychologie",
    "Politik & Wirtschaft",
    "Wissenschaft & Natur",
    "Geschichte & Biografien",
    "Religion & Spiritualität",
    "Lyrik & Theater",
    "Abenteuer & Western",
    "Humor & Satire",
    "Liebe & Gesellschaft",
    "Jugendbücher",
    "Romane & Klassiker",
    "Sachbücher & Essays",
}

VIDEO_EXTS = {".webm", ".mp4", ".mkv", ".m4v", ".mov"}
AUDIO_EXTS = {".mp3", ".m4a", ".m4b", ".opus", ".ogg", ".flac", ".wav", ".aac"}
YOUTUBE_AUDIO_CATEGORY = "YouTube Audio"
CHANNEL_CACHE_FILE = YOUTUBE_DIR / ".channel-cache.json"
PROTECTED_YT_FOLDERS = {"Serien", "Studyflix", "Mediathek", "YouTube Audio"}
TOPIC_YT_FOLDERS = {
    "Dokus", "Wissenschaft", "Self-Help", "Technik & KI", "Gaming",
    "Anime & Kurzfilme", "Umwelt", "Geschichte & Politik", "Wirtschaft", "Musik",
}
YT_ID_RE = re.compile(r"\[([\w-]{11})\]$")
ALWAYS_CHANNEL_FOLDERS = {"Vsauce", "Simplicissimus", "Kurzgesagt", "Veritasium", "Ken", "Studyflix"}
BOOK_EXTS = {".epub", ".pdf"}
MIN_FILE_AGE_SECS = 30  # avoid touching files still being written by MeTube


def classify_book(title: str, subjs: list[str]) -> str:
    blob = " | ".join(subjs).lower() + " | " + title.lower()
    if any(k in blob for k in ["science fiction", "utopias", "time travel", "mars", "space", "dystopi", "future"]):
        return "Sci-Fi & Utopien"
    if any(k in blob for k in ["horror", "ghost stories", "vampires", "supernatural", "gothic", "terror", "macabre", "frankenstein", "dracula"]):
        return "Horror & Mystery"
    if any(k in blob for k in ["detective", "mystery", "crime", "burglars", "murder", "holmes", "lupin", "thriller"]):
        return "Krimi & Thriller"
    if any(k in blob for k in ["fantasy", "fairy tales", "mythology", "folklore", "legends", "fables", "magic", "wizards", "arthurian"]):
        return "Fantasy & Mythen"
    if any(k in blob for k in ["philosophy", "ethics", "metaphysics", "stoic", "nietzsche", "kant", "plato", "aristotle", "logic", "conduct of life"]):
        return "Philosophie"
    if any(k in blob for k in ["psychology", "psychoanalysis", "mental", "psychiatry", "dreams", "freud", "jung"]):
        return "Psychologie"
    if any(k in blob for k in ["economics", "political", "socialism", "capitalism", "government", "sociology", "law", "state", "warfare", "military art", "strategy"]):
        return "Politik & Wirtschaft"
    if any(k in blob for k in ["science", "physics", "biology", "evolution", "astronomy", "mathematics", "medicine", "chemistry", "natural history", "geology", "darwin", "relativity"]):
        return "Wissenschaft & Natur"
    if any(k in blob for k in ["history", "biography", "autobiography", "memoirs", "diaries", "letters", "ancient", "middle ages", "revolution", "civilization", "voyages and travels", "description and travel", "expedition"]):
        return "Geschichte & Biografien"
    if any(k in blob for k in ["religion", "bible", "buddhism", "hinduism", "islam", "christianity", "theology", "occult", "esoteric", "mysticism"]):
        return "Religion & Spiritualität"
    if any(k in blob for k in ["poetry", "poems", "drama", "plays", "tragedies", "comedies", "shakespeare", "sonnets", "epic"]):
        return "Lyrik & Theater"
    if any(k in blob for k in ["adventure", "sea stories", "western stories", "pirates", "survival", "shipwrecks", "frontier", "hunting", "safari"]):
        return "Abenteuer & Western"
    if any(k in blob for k in ["humor", "satire", "wit and humor", "comedy"]):
        return "Humor & Satire"
    if any(k in blob for k in ["love stories", "romance", "courtship", "marriage -- fiction", "domestic fiction"]):
        return "Liebe & Gesellschaft"
    if any(k in blob for k in ["children", "juvenile", "youth", "boys -- fiction", "girls -- fiction"]):
        return "Jugendbücher"
    if any(k in blob for k in ["fiction", "novel", "short stories", "novelle", "roman", "erzählung", "tales"]):
        return "Romane & Klassiker"
    return "Sachbücher & Essays"


def _clean_summary(text: str) -> str:
    s = re.sub(r"\s+", " ", (text or "")).strip()
    s = re.sub(r"\s*\(This is an automatically generated summary\.?\)\s*$", "", s, flags=re.I)
    return s.strip()


def _clean_subjects(raw: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        clean = item.split("--")[0].strip()
        if not clean or clean.lower() in ("fiction", "text"):
            continue
        key = clean.lower()
        if key not in seen:
            seen.add(key)
            out.append(clean)
        if len(out) >= 5:
            break
    if not out:
        for item in raw:
            clean = item.split("--")[0].strip()
            if clean and clean.lower() not in seen:
                seen.add(clean.lower())
                out.append(clean)
            if len(out) >= 3:
                break
    return out


def fetch_gutenberg_summary(gid: str) -> str:
    url = f"https://www.gutenberg.org/cache/epub/{gid}/pg{gid}.rdf"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "OfflineMedia/1.7"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = resp.read().decode("utf-8", "ignore")
        m = re.search(r"<pgterms:marc520[^>]*>(.*?)</pgterms:marc520>", raw, re.S | re.I)
        if m:
            txt = re.sub(r"<[^>]+>", "", m.group(1))
            # unescape basic XML entities
            txt = txt.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'")
            return _clean_summary(txt)
    except Exception:
        pass
    return ""


def estimate_epub_reading(z: zipfile.ZipFile) -> tuple[int, int]:
    """Estimates paperback page count (~1800 text chars/page) and reading minutes (~45 pages/h)."""
    total_chars = 0
    for name in z.namelist():
        low = name.lower()
        if not low.endswith((".xhtml", ".html", ".htm")):
            continue
        if any(k in low for k in ("toc.", "nav.", "cover.")):
            continue
        try:
            raw = z.read(name).decode("utf-8", "ignore")
            raw = HTML_SKIP_RE.sub(" ", raw)
            text = HTML_TAG_RE.sub(" ", raw)
            text = re.sub(r"\s+", " ", text).strip()
            total_chars += len(text)
        except Exception:
            continue
    if total_chars < 500:
        return 0, 0
    pages = max(5, round(total_chars / 1800))
    read_mins = max(5, round((pages / 45.0) * 60))
    return pages, read_mins


def read_epub_meta(epub_path: Path, compute_length: bool = True) -> tuple[list[str], str, str, str | None, int, int]:
    subjs: list[str] = []
    lang = "en"
    desc = ""
    gid: str | None = None
    pages = 0
    read_mins = 0
    # Check filename/parent folder for explicit [pg-1234] code first
    for probe in (epub_path.stem, epub_path.parent.name):
        m_code = re.search(r"\[pg-(\d+)\]", probe, re.I)
        if m_code:
            gid = m_code.group(1)
            break
    if epub_path.suffix.lower() != ".epub":
        return subjs, lang, desc, gid, pages, read_mins  # PDFs: genre from the title only
    try:
        with zipfile.ZipFile(epub_path) as z:
            opf = next((n for n in z.namelist() if n.endswith(".opf")), None)
            if opf:
                opf_bytes = z.read(opf)
                root = ET.fromstring(opf_bytes)
                ns = {"dc": "http://purl.org/dc/elements/1.1/"}
                subjs = [e.text.strip() for e in root.findall(".//dc:subject", ns) if e.text]
                langs = [e.text.strip().lower()[:2] for e in root.findall(".//dc:language", ns) if e.text]
                if langs:
                    lang = langs[0]
                descs = [e.text.strip() for e in root.findall(".//dc:description", ns) if e.text and e.text.strip()]
                if descs:
                    desc = _clean_summary(re.sub(r"<[^>]+>", " ", descs[0]))
                if not gid:
                    m = re.search(r"gutenberg\.org/(?:ebooks/|files/)?(\d+)", opf_bytes.decode("utf-8", "ignore"))
                    if m:
                        gid = m.group(1)
            if compute_length:
                pages, read_mins = estimate_epub_reading(z)
    except Exception:
        pass
    return subjs, lang, desc, gid, pages, read_mins


def build_meta_entry(
    book_path: Path,
    genre: str,
    subjs: list[str],
    lang: str,
    desc: str,
    gid: str | None,
    pages: int = 0,
    read_mins: int = 0,
    fetch_online: bool = True,
) -> dict:
    if not desc and gid and fetch_online:
        desc = fetch_gutenberg_summary(gid)
    entry: dict = {"genre": genre, "lang": lang}
    if gid:
        entry["id"] = f"pg-{gid}"
    if pages > 0:
        entry["pages"] = pages
    if read_mins > 0:
        entry["read_mins"] = read_mins
    clean_subjs = _clean_subjects(subjs)
    if clean_subjs:
        entry["subjects"] = clean_subjs
    if desc:
        entry["desc"] = desc
    return entry


def sort_new_books() -> int:
    if not BUECHER_DIR.exists():
        return 0

    meta: dict[str, dict] = {}
    if BOOKS_META_FILE.exists():
        try:
            meta = json.loads(BOOKS_META_FILE.read_text(encoding="utf-8"))
        except Exception:
            meta = {}

    now = time.time()
    moved = 0
    changed_meta = False

    # Case 1: Loose .epub/.pdf directly in ~/Medien/Buecher/
    for f in sorted(BUECHER_DIR.iterdir()):
        if f.name.startswith("."):
            continue
        if f.is_file() and f.suffix.lower() in BOOK_EXTS:
            if now - f.stat().st_mtime < MIN_FILE_AGE_SECS:
                continue
            subjs, lang, desc, gid, pages, read_mins = read_epub_meta(f)
            genre = classify_book(f.stem, subjs)
            target_dir = BUECHER_DIR / genre / f.stem
            target_dir.mkdir(parents=True, exist_ok=True)
            dst = target_dir / f.name
            shutil.move(str(f), str(dst))
            rel = dst.relative_to(BUECHER_DIR).as_posix()
            meta[rel] = build_meta_entry(dst, genre, subjs, lang, desc, gid, pages=pages, read_mins=read_mins)
            moved += 1
            changed_meta = True

        # Case 2: Unsorted book directory directly in ~/Medien/Buecher/<Book - Author>/
        elif f.is_dir() and f.name not in BOOK_GENRES:
            epubs = [e for e in f.iterdir() if e.suffix.lower() in BOOK_EXTS]
            if not epubs:
                continue
            if any(now - e.stat().st_mtime < MIN_FILE_AGE_SECS for e in epubs):
                continue
            subjs, lang, desc, gid, pages, read_mins = read_epub_meta(epubs[0])
            genre = classify_book(f.name, subjs)
            genre_dir = BUECHER_DIR / genre
            genre_dir.mkdir(parents=True, exist_ok=True)
            dst_dir = genre_dir / f.name
            if dst_dir.exists():
                shutil.rmtree(dst_dir)
            os.rename(f, dst_dir)
            for e in (e for e in dst_dir.iterdir() if e.suffix.lower() in BOOK_EXTS):
                rel = e.relative_to(BUECHER_DIR).as_posix()
                e_subjs, e_lang, e_desc, e_gid, e_pages, e_mins = read_epub_meta(e)
                meta[rel] = build_meta_entry(e, genre, e_subjs, e_lang, e_desc, e_gid, pages=e_pages, read_mins=e_mins)
            moved += 1
            changed_meta = True

    if changed_meta:
        # Prune entries whose files no longer exist
        meta = {k: v for k, v in meta.items() if (BUECHER_DIR / k).exists()}
        BOOKS_META_FILE.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

    return moved


def classify_video(title: str) -> str:
    t = f" {title.lower()} "
    if any(k in t for k in ["south park"]):
        return "South Park"
    if any(k in t for k in ["anime", "manga", "kurzfilm", "short film", "animation", "studio ghibli", "ghibli", "naruto", "one piece"]):
        return "Anime & Kurzfilme"
    if any(k in t for k in ["clash", "minecraft", "elden ring", "gaming", "speedrun", "bossfight", "gameplay", "esport", "nintendo", "playstation", "zelda", "fortnite", "valorant", "videospiel"]):
        return "Gaming"
    if any(k in t for k in ["jazz", "lofi", "lo-fi", "album", "playlist", "soundtrack", "mix", "live session", "concert", "konzert", "beats", "piano", "guitar"]):
        return "Musik"
    if any(k in t for k in ["dopamine", "dopamin", "habit", "gewohnheit", "productive", "produktiv", "kaizen", "lazy", "faul", "mindset", "discipline", "disziplin", "focus", "fokus", "unfair advantage", "your 20s", "self-help", "self improvement", "procrastin", "motivation", "psycholog", "philosoph", "stoic", "stoiz"]):
        return "Self-Help"
    if any(k in t for k in ["klima", "climate", "umwelt", "energiewende", "solar", "ocean", "ozean", "forest", "wald", "rewilding", "ecosystem", "ökosystem", "naturschutz", "planet wild", "ecosia", "plastic", "plastik", "co2", "asbest"]):
        return "Umwelt"
    if any(k in t for k in ["gehirn", "brain", "fett", "gesundheit", "health", "medizin", "biology", "biologie", "physik", "physics", "universum", "universe", "quantum", "quanten", "evolution", "dna", "kurzgesagt", "schlaf", "sleep", "ernährung", "nutrition", "körper", "body", "chemie", "chemical", "battery", "batterie", "wissenschaft", "science"]):
        return "Wissenschaft"
    if any(k in t for k in [" ki ", " ai ", "chatgpt", "openai", "claude", "llm", "robot", "programm", "coding", "linux", "docker", "server", "hardware", "chip", "gpu", "nvidia", "apple", "android", "software", "tech", "algorithm", "hack", "cyber", "elektronik"]):
        return "Technik & KI"
    if any(k in t for k in ["wirtschaft", "finanz", "aktien", "etf", "geld", "money", "economy", "economic", "inflation", "bank", "kapital", "startup", "business", "invest"]):
        return "Wirtschaft"
    if any(k in t for k in ["geschichte", "history", "krieg", "war", "politik", "politic", "empire", "reich", "mittelalter", "antike", "jahrhundert", "staat", "demokratie", "diktat", "todesstrafe", "gefängnis", "prison"]):
        return "Geschichte & Politik"
    return "Dokus"


def sort_new_youtube_videos() -> int:
    if not YOUTUBE_DIR.exists():
        return 0

    now = time.time()
    moved = 0
    media_exts = VIDEO_EXTS | AUDIO_EXTS

    for f in sorted(YOUTUBE_DIR.iterdir()):
        if not f.is_file() or f.name.startswith(".") or ".syncthing." in f.name:
            continue
        ext_low = f.suffix.lower()
        if ext_low not in media_exts:
            continue
        if now - f.stat().st_mtime < MIN_FILE_AGE_SECS:
            continue

        stem = f.stem
        is_audio = ext_low in AUDIO_EXTS
        category = YOUTUBE_AUDIO_CATEGORY if is_audio else classify_video(stem)
        target_dir = YOUTUBE_DIR / category
        target_dir.mkdir(parents=True, exist_ok=True)

        # Move main media file
        dst_main = target_dir / f.name
        try:
            os.rename(f, dst_main)
        except OSError:
            shutil.move(str(f), str(dst_main))

        # Check if another video/audio with the same stem remains in root
        sibling_remains = any(
            (YOUTUBE_DIR / f"{stem}{other_ext}").exists()
            for other_ext in media_exts
            if other_ext != ext_low
        )

        # Move (or copy if another format with same stem remains) sidecar files
        for ext in [".jpg", ".jpeg", ".webp", ".png", ".nfo"]:
            src = YOUTUBE_DIR / f"{stem}{ext}"
            if src.exists() and src.is_file():
                dst = target_dir / src.name
                if sibling_remains:
                    shutil.copy2(str(src), str(dst))
                else:
                    try:
                        os.rename(src, dst)
                    except OSError:
                        shutil.move(str(src), str(dst))

        # Update poster path inside .nfo for Jellyfin if present
        nfo_dst = target_dir / f"{stem}.nfo"
        if nfo_dst.exists():
            try:
                content = nfo_dst.read_text(encoding="utf-8")
                old_p = f"/media/youtube/{stem}.jpg"
                new_p = f"/media/youtube/{category}/{stem}.jpg"
                if old_p in content:
                    nfo_dst.write_text(content.replace(old_p, new_p), encoding="utf-8")
            except OSError:
                pass

        moved += 1
        kind_label = "audio" if is_audio else "video"
        print(f"Sorted {kind_label} -> {category}/{f.name}")

    return moved


def normalize_channel_name(raw: str) -> str:
    s = re.sub(r"\s+", " ", (raw or "")).strip()
    if not s:
        return ""
    low = s.lower()
    if "kurzgesagt" in low:
        return "Kurzgesagt"
    if low == "vsauce":
        return "Vsauce"
    if low == "studyflix":
        return "Studyflix"
    s = re.sub(r'[/\\:*?"<>|]+', " ", s).strip(" .")
    return s[:60]


def lookup_youtube_channel(vid: str, cache: dict[str, str]) -> str:
    if vid in cache:
        return cache[vid]
    url = f"https://www.youtube.com/oembed?format=json&url=https://www.youtube.com/watch?v={vid}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "OfflineMedia/1.0"})
        with urllib.request.urlopen(req, timeout=6) as r:
            data = json.loads(r.read().decode("utf-8", "ignore"))
        ch = normalize_channel_name(data.get("author_name", ""))
        if ch:
            cache[vid] = ch
        return ch
    except Exception:
        return ""


def _move_with_sidecars(src: Path, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    stem = src.stem
    src_dir = src.parent
    dst = target_dir / src.name
    if src.resolve() == dst.resolve():
        return
    try:
        os.rename(src, dst)
    except OSError:
        shutil.move(str(src), str(dst))
    for ext in (".jpg", ".jpeg", ".webp", ".png", ".nfo"):
        sc = src_dir / f"{stem}{ext}"
        if sc.is_file():
            sc_dst = target_dir / sc.name
            try:
                os.rename(sc, sc_dst)
            except OSError:
                shutil.move(str(sc), str(sc_dst))


def group_youtube_by_channel() -> int:
    """Groups YouTube videos from the same channel into ~/Medien/YouTube/<Channel>/
    once a channel has >= 2 videos (or is a known channel folder). Single-video
    channels remain neatly in their coarse topic folder."""
    if not YOUTUBE_DIR.exists():
        return 0

    cache: dict[str, str] = {}
    if CHANNEL_CACHE_FILE.is_file():
        try:
            cache = json.loads(CHANNEL_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    watched_ids: set[str] = set()
    ev_file = YOUTUBE_DIR / ".offlinemedia-events.json"
    if ev_file.is_file():
        try:
            ev_data = json.loads(ev_file.read_text(encoding="utf-8"))
            raw = ev_data.get("events", ev_data)
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if isinstance(v, dict) and v.get("watched"):
                        watched_ids.add(v.get("videoId") or k)
        except Exception:
            pass

    now = time.time()
    candidates: list[tuple[Path, str]] = []  # (video_path, video_id)
    for d in sorted(YOUTUBE_DIR.iterdir()):
        if not d.is_dir() or d.name.startswith(".") or d.name in PROTECTED_YT_FOLDERS:
            continue
        for f in sorted(d.iterdir()):
            if not f.is_file() or f.name.startswith(".") or ".syncthing." in f.name:
                continue
            if f.suffix.lower() not in VIDEO_EXTS:
                continue
            if now - f.stat().st_mtime < MIN_FILE_AGE_SECS:
                continue
            m = YT_ID_RE.search(f.stem)
            if m and m.group(1) not in watched_ids:
                candidates.append((f, m.group(1)))

    # Fetch missing channel names in parallel
    missing = sorted({vid for _, vid in candidates if vid not in cache})
    if missing:
        def _fetch(vid: str) -> tuple[str, str]:
            return vid, lookup_youtube_channel(vid, {})

        with ThreadPoolExecutor(max_workers=8) as pool:
            for vid, ch in pool.map(_fetch, missing):
                if ch:
                    cache[vid] = ch
        CHANNEL_CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")

    by_channel: dict[str, list[Path]] = {}
    for f, vid in candidates:
        ch = normalize_channel_name(cache.get(vid, ""))
        if not ch or ch in PROTECTED_YT_FOLDERS or ch in TOPIC_YT_FOLDERS:
            continue
        by_channel.setdefault(ch, []).append(f)

    existing_channel_dirs = {
        d.name for d in YOUTUBE_DIR.iterdir()
        if d.is_dir() and not d.name.startswith(".") and d.name not in PROTECTED_YT_FOLDERS and d.name not in TOPIC_YT_FOLDERS
    }

    moved = 0
    for ch, files in sorted(by_channel.items()):
        if len(files) < 2 and ch not in existing_channel_dirs and ch not in ALWAYS_CHANNEL_FOLDERS:
            continue
        target_dir = YOUTUBE_DIR / ch
        for f in files:
            if f.parent.name != ch:
                _move_with_sidecars(f, target_dir)
                moved += 1
                print(f"Channel -> {ch}/{f.name}")

    # Prune empty topic/channel folders
    for d in list(YOUTUBE_DIR.iterdir()):
        if d.is_dir() and not d.name.startswith(".") and d.name not in PROTECTED_YT_FOLDERS:
            try:
                if not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass

    return moved


def sync_books_meta_and_archive() -> tuple[int, int]:
    """Locally fills missing pages/read_mins/id in .books-meta.json and keeps Buecher/.downloaded-ids.txt current."""
    if not BUECHER_DIR.exists():
        return 0, 0

    meta: dict[str, dict] = {}
    if BOOKS_META_FILE.exists():
        try:
            meta = json.loads(BOOKS_META_FILE.read_text(encoding="utf-8"))
        except Exception:
            meta = {}

    existing_arch: set[str] = set()
    if BOOKS_ARCHIVE_FILE.exists():
        try:
            for line in BOOKS_ARCHIVE_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
                cid = line.split("\t", 1)[0].strip().lower()
                if cid:
                    existing_arch.add(cid)
        except OSError:
            pass

    meta_updated = 0
    new_arch_lines: list[str] = []

    for root, dirs, files in os.walk(BUECHER_DIR):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        root_path = Path(root)
        for fn in files:
            if fn.startswith(".") or ".syncthing." in fn or fn.endswith(".part"):
                continue
            p = root_path / fn
            if p.suffix.lower() not in BOOK_EXTS:
                continue
            rel = p.relative_to(BUECHER_DIR).as_posix()
            cur = dict(meta.get(rel) or {})
            need_epub_read = (
                p.suffix.lower() == ".epub"
                and (not cur.get("pages") or not cur.get("read_mins") or not cur.get("id"))
            )
            if need_epub_read or not cur:
                subjs, lang, desc, gid, pages, read_mins = read_epub_meta(p, compute_length=True)
                genre = cur.get("genre") or (rel.split("/")[0] if "/" in rel else classify_book(p.stem, subjs))
                cur["genre"] = genre
                cur["lang"] = cur.get("lang") or lang
                if gid and not cur.get("id"):
                    cur["id"] = f"pg-{gid}"
                if pages > 0 and not cur.get("pages"):
                    cur["pages"] = pages
                if read_mins > 0 and not cur.get("read_mins"):
                    cur["read_mins"] = read_mins
                if not cur.get("subjects"):
                    cs = _clean_subjects(subjs)
                    if cs:
                        cur["subjects"] = cs
                if not cur.get("desc") and desc:
                    cur["desc"] = desc
                meta[rel] = cur
                meta_updated += 1

            code = str(cur.get("id") or "").strip().lower()
            if not code:
                m_c = BOOK_CODE_RE.search(p.stem) or BOOK_CODE_RE.search(root_path.name)
                if m_c:
                    code = m_c.group(1).lower()
            if code and code not in existing_arch:
                existing_arch.add(code)
                parent_clean = BOOK_CODE_RE.sub("", root_path.name).strip() if root_path != BUECHER_DIR else ""
                if " - " in parent_clean:
                    t_part, a_part = parent_clean.rsplit(" - ", 1)
                else:
                    t_part = BOOK_CODE_RE.sub("", p.stem).strip()
                    a_part = ""
                new_arch_lines.append(
                    f"{code}\t{t_part.replace(chr(9), ' ').strip()}\t{a_part.replace(chr(9), ' ').strip()}\n"
                )

    pruned_meta = {k: v for k, v in meta.items() if (BUECHER_DIR / k).exists()}
    if meta_updated > 0 or len(pruned_meta) != len(meta):
        BOOKS_META_FILE.write_text(json.dumps(pruned_meta, ensure_ascii=False), encoding="utf-8")

    if new_arch_lines:
        try:
            with BOOKS_ARCHIVE_FILE.open("a", encoding="utf-8") as fh:
                fh.writelines(new_arch_lines)
        except OSError:
            pass

    return meta_updated, len(new_arch_lines)


def sync_youtube_archive() -> int:
    """Keeps ~/Medien/YouTube/.downloaded-ids.txt up to date with all [11-char-ID] videos on disk."""
    if not YOUTUBE_DIR.exists():
        return 0
    existing: set[str] = set()
    if YOUTUBE_ARCHIVE_FILE.exists():
        try:
            for line in YOUTUBE_ARCHIVE_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
                vid = line.split("\t", 1)[0].strip()
                if vid:
                    existing.add(vid)
        except OSError:
            pass

    media_exts = VIDEO_EXTS | AUDIO_EXTS
    new_lines: list[str] = []
    for root, dirs, files in os.walk(YOUTUBE_DIR):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in files:
            if fn.startswith(".") or ".syncthing." in fn or fn.endswith(".part"):
                continue
            p = Path(root) / fn
            if p.suffix.lower() not in media_exts:
                continue
            m = YT_ID_RE.search(p.stem)
            if not m:
                continue
            vid = m.group(1)
            if vid in existing:
                continue
            existing.add(vid)
            title = YT_ID_RE.sub("", p.stem).strip().replace("\t", " ")
            new_lines.append(f"{vid}\t{title}\n")

    if new_lines:
        try:
            with YOUTUBE_ARCHIVE_FILE.open("a", encoding="utf-8") as fh:
                fh.writelines(new_lines)
        except OSError:
            pass
    return len(new_lines)


def enrich_existing_books_meta(max_workers: int = 16) -> tuple[int, int]:
    """Backfills missing subjects, descriptions, and reading estimates in .books-meta.json."""
    if not BUECHER_DIR.exists():
        return 0, 0
    meta: dict[str, dict] = {}
    if BOOKS_META_FILE.exists():
        try:
            meta = json.loads(BOOKS_META_FILE.read_text(encoding="utf-8"))
        except Exception:
            meta = {}

    tasks: list[tuple[str, Path, str, list[str], str, str, str | None, int, int]] = []
    for root, dirs, files in os.walk(BUECHER_DIR):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in files:
            if fn.startswith(".") or ".syncthing." in fn:
                continue
            p = Path(root) / fn
            if p.suffix.lower() not in BOOK_EXTS:
                continue
            rel = p.relative_to(BUECHER_DIR).as_posix()
            cur = meta.get(rel) or {}
            if cur.get("desc") and cur.get("subjects") and cur.get("pages") and cur.get("read_mins"):
                continue
            subjs, lang, desc, gid, pages, read_mins = read_epub_meta(p, compute_length=True)
            genre = cur.get("genre") or (rel.split("/")[0] if "/" in rel else classify_book(p.stem, subjs))
            lang = cur.get("lang") or lang
            tasks.append((rel, p, genre, subjs, lang, desc or cur.get("desc", ""), gid, pages, read_mins))

    updated = 0
    with_desc = 0

    def worker(t):
        rel, p, genre, subjs, lang, desc, gid, pages, read_mins = t
        return rel, build_meta_entry(p, genre, subjs, lang, desc, gid, pages=pages, read_mins=read_mins, fetch_online=True)

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(worker, t) for t in tasks]
        for i, fut in enumerate(as_completed(futs), 1):
            rel, entry = fut.result()
            meta[rel] = entry
            updated += 1
            if entry.get("desc"):
                with_desc += 1
            if i % 200 == 0:
                print(f"Enriched {i}/{len(tasks)} books ({with_desc} descriptions)...", flush=True)

    meta = {k: v for k, v in meta.items() if (BUECHER_DIR / k).exists()}
    BOOKS_META_FILE.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return updated, with_desc


def main() -> None:
    if "--enrich-meta" in sys.argv:
        updated, with_desc = enrich_existing_books_meta()
        _, arch_b = sync_books_meta_and_archive()
        print(f"Enriched {updated} books ({with_desc} with descriptions, +{arch_b} archived IDs).")
        return
    b = sort_new_books()
    v = sort_new_youtube_videos()
    c = group_youtube_by_channel()
    bm, ba = sync_books_meta_and_archive()
    ya = sync_youtube_archive()
    print(
        f"Auto-sort complete: {b} new books, {v} new videos sorted, {c} grouped by channel, "
        f"{bm} book metas updated, +{ba} book IDs / +{ya} YouTube IDs archived."
    )


if __name__ == "__main__":
    main()
