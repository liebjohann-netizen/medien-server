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


def read_epub_meta(epub_path: Path) -> tuple[list[str], str, str, str | None]:
    subjs: list[str] = []
    lang = "en"
    desc = ""
    gid: str | None = None
    if epub_path.suffix.lower() != ".epub":
        return subjs, lang, desc, gid  # PDFs: genre from the title only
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
                m = re.search(r"gutenberg\.org/(?:ebooks/|files/)?(\d+)", opf_bytes.decode("utf-8", "ignore"))
                if m:
                    gid = m.group(1)
    except Exception:
        pass
    return subjs, lang, desc, gid


def build_meta_entry(book_path: Path, genre: str, subjs: list[str], lang: str, desc: str, gid: str | None, fetch_online: bool = True) -> dict:
    if not desc and gid and fetch_online:
        desc = fetch_gutenberg_summary(gid)
    entry: dict = {"genre": genre, "lang": lang}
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
            subjs, lang, desc, gid = read_epub_meta(f)
            genre = classify_book(f.stem, subjs)
            target_dir = BUECHER_DIR / genre / f.stem
            target_dir.mkdir(parents=True, exist_ok=True)
            dst = target_dir / f.name
            shutil.move(str(f), str(dst))
            rel = dst.relative_to(BUECHER_DIR).as_posix()
            meta[rel] = build_meta_entry(dst, genre, subjs, lang, desc, gid)
            moved += 1
            changed_meta = True

        # Case 2: Unsorted book directory directly in ~/Medien/Buecher/<Book - Author>/
        elif f.is_dir() and f.name not in BOOK_GENRES:
            epubs = [e for e in f.iterdir() if e.suffix.lower() in BOOK_EXTS]
            if not epubs:
                continue
            if any(now - e.stat().st_mtime < MIN_FILE_AGE_SECS for e in epubs):
                continue
            subjs, lang, desc, gid = read_epub_meta(epubs[0])
            genre = classify_book(f.name, subjs)
            genre_dir = BUECHER_DIR / genre
            genre_dir.mkdir(parents=True, exist_ok=True)
            dst_dir = genre_dir / f.name
            if dst_dir.exists():
                shutil.rmtree(dst_dir)
            os.rename(f, dst_dir)
            for e in (e for e in dst_dir.iterdir() if e.suffix.lower() in BOOK_EXTS):
                rel = e.relative_to(BUECHER_DIR).as_posix()
                e_subjs, e_lang, e_desc, e_gid = read_epub_meta(e)
                meta[rel] = build_meta_entry(e, genre, e_subjs, e_lang, e_desc, e_gid)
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


def enrich_existing_books_meta(max_workers: int = 16) -> tuple[int, int]:
    """Backfills missing subjects and descriptions in .books-meta.json for all existing books."""
    if not BUECHER_DIR.exists():
        return 0, 0
    meta: dict[str, dict] = {}
    if BOOKS_META_FILE.exists():
        try:
            meta = json.loads(BOOKS_META_FILE.read_text(encoding="utf-8"))
        except Exception:
            meta = {}

    tasks: list[tuple[str, Path, str, list[str], str, str, str | None]] = []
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
            if cur.get("desc") and cur.get("subjects"):
                continue
            subjs, lang, desc, gid = read_epub_meta(p)
            genre = cur.get("genre") or (rel.split("/")[0] if "/" in rel else classify_book(p.stem, subjs))
            lang = cur.get("lang") or lang
            tasks.append((rel, p, genre, subjs, lang, desc or cur.get("desc", ""), gid))

    updated = 0
    with_desc = 0

    def worker(t):
        rel, p, genre, subjs, lang, desc, gid = t
        return rel, build_meta_entry(p, genre, subjs, lang, desc, gid, fetch_online=True)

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
        print(f"Enriched {updated} books ({with_desc} with descriptions).")
        return
    b = sort_new_books()
    v = sort_new_youtube_videos()
    print(f"Auto-sort complete: {b} new books, {v} new videos sorted.")


if __name__ == "__main__":
    main()
