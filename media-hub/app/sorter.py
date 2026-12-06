"""
Lightweight, zero-dependency media sorter & sidecar cleaner for OfflineMedia.
Mirrors scripts/auto-sort-media.py so the Media-Cockpit can sort newly uploaded
books (EPUB/PDF) and loose videos directly inside the container.
"""

import json
import os
import re
import shutil
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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

VIDEO_CATEGORIES = [
    "Dokus",
    "Wissenschaft",
    "Technik & KI",
    "Self-Help",
    "Umwelt",
    "Wirtschaft",
    "Geschichte & Politik",
    "Gaming",
    "Musik",
    "Anime & Kurzfilme",
    "Mediathek",
    "Serien",
]

VIDEO_EXTS = {".webm", ".mp4", ".mkv", ".m4v", ".mov"}
AUDIO_EXTS = {".mp3", ".m4a", ".m4b", ".opus", ".ogg", ".flac", ".wav", ".aac"}
YOUTUBE_AUDIO_CATEGORY = "YouTube Audio"
BOOK_EXTS = {".epub", ".pdf"}
SIDECAR_EXTS = {".jpg", ".jpeg", ".webp", ".png", ".nfo"}
ORPHAN_CLEAN_EXTS = {".jpg", ".jpeg", ".webp", ".nfo"}


def classify_book(title: str, subjs: List[str]) -> str:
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


def _clean_summary(text: str) -> str:
    s = re.sub(r"\s+", " ", (text or "")).strip()
    s = re.sub(r"\s*\(This is an automatically generated summary\.?\)\s*$", "", s, flags=re.I)
    return s.strip()


def _clean_subjects(raw: List[str]) -> List[str]:
    out: List[str] = []
    seen = set()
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


def read_epub_meta(epub_path: Path) -> Tuple[List[str], str, str]:
    subjs: List[str] = []
    lang = "en"
    desc = ""
    if epub_path.suffix.lower() != ".epub":
        return subjs, lang, desc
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
    except Exception:
        pass
    return subjs, lang, desc


def _build_meta_entry(genre: str, subjs: List[str], lang: str, desc: str) -> Dict[str, Any]:
    entry: Dict[str, Any] = {"genre": genre, "lang": lang}
    clean_subjs = _clean_subjects(subjs)
    if clean_subjs:
        entry["subjects"] = clean_subjs
    if desc:
        entry["desc"] = desc
    return entry


def sort_new_books(media_root: Path, min_age_secs: int = 30) -> int:
    buecher_dir = media_root / "Buecher"
    if not buecher_dir.exists():
        return 0

    meta_file = buecher_dir / ".books-meta.json"
    meta: Dict[str, Dict[str, Any]] = {}
    if meta_file.exists():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            meta = {}

    now = time.time()
    moved = 0
    changed_meta = False

    for f in sorted(buecher_dir.iterdir()):
        if f.name.startswith(".") or ".syncthing." in f.name:
            continue
        if f.is_file() and f.suffix.lower() in BOOK_EXTS:
            try:
                if min_age_secs > 0 and now - f.stat().st_mtime < min_age_secs:
                    continue
            except OSError:
                continue
            subjs, lang, desc = read_epub_meta(f)
            genre = classify_book(f.stem, subjs)
            target_dir = buecher_dir / genre / f.stem
            target_dir.mkdir(parents=True, exist_ok=True)
            dst = target_dir / f.name
            if dst.exists():
                n = 2
                while dst.exists():
                    dst = target_dir / f"{f.stem} ({n}){f.suffix}"
                    n += 1
            shutil.move(str(f), str(dst))
            rel = dst.relative_to(buecher_dir).as_posix()
            meta[rel] = _build_meta_entry(genre, subjs, lang, desc)
            moved += 1
            changed_meta = True

        elif f.is_dir() and f.name not in BOOK_GENRES:
            epubs = [e for e in f.iterdir() if e.is_file() and e.suffix.lower() in BOOK_EXTS]
            if not epubs:
                continue
            try:
                if min_age_secs > 0 and any(now - e.stat().st_mtime < min_age_secs for e in epubs):
                    continue
            except OSError:
                continue
            subjs, lang, desc = read_epub_meta(epubs[0])
            genre = classify_book(f.name, subjs)
            genre_dir = buecher_dir / genre
            genre_dir.mkdir(parents=True, exist_ok=True)
            dst_dir = genre_dir / f.name
            if dst_dir.exists():
                shutil.rmtree(dst_dir, ignore_errors=True)
            shutil.move(str(f), str(dst_dir))
            for e in (e for e in dst_dir.iterdir() if e.is_file() and e.suffix.lower() in BOOK_EXTS):
                rel = e.relative_to(buecher_dir).as_posix()
                e_subjs, e_lang, e_desc = read_epub_meta(e)
                meta[rel] = _build_meta_entry(genre, e_subjs, e_lang, e_desc)
            moved += 1
            changed_meta = True

    if changed_meta:
        meta = {k: v for k, v in meta.items() if (buecher_dir / k).exists()}
        meta_file.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

    return moved


def sort_new_youtube_videos(media_root: Path, min_age_secs: int = 30) -> int:
    yt_dir = media_root / "YouTube"
    if not yt_dir.exists():
        return 0

    now = time.time()
    moved = 0
    media_exts = VIDEO_EXTS | AUDIO_EXTS

    for f in sorted(yt_dir.iterdir()):
        if not f.is_file() or f.name.startswith(".") or ".syncthing." in f.name:
            continue
        ext_low = f.suffix.lower()
        if ext_low not in media_exts:
            continue
        try:
            if min_age_secs > 0 and now - f.stat().st_mtime < min_age_secs:
                continue
        except OSError:
            continue

        stem = f.stem
        category = YOUTUBE_AUDIO_CATEGORY if ext_low in AUDIO_EXTS else classify_video(stem)
        target_dir = yt_dir / category
        target_dir.mkdir(parents=True, exist_ok=True)

        dst_main = target_dir / f.name
        try:
            os.replace(f, dst_main)
        except OSError:
            shutil.move(str(f), str(dst_main))

        sibling_remains = any(
            (yt_dir / f"{stem}{other_ext}").exists()
            for other_ext in media_exts
            if other_ext != ext_low
        )

        for ext in [".jpg", ".jpeg", ".webp", ".png", ".nfo"]:
            src = yt_dir / f"{stem}{ext}"
            if src.exists() and src.is_file():
                dst = target_dir / src.name
                if sibling_remains:
                    shutil.copy2(str(src), str(dst))
                else:
                    try:
                        os.replace(src, dst)
                    except OSError:
                        shutil.move(str(src), str(dst))

        moved += 1

    return moved


def count_unsorted(media_root: Path) -> Dict[str, int]:
    loose_videos = 0
    yt_dir = media_root / "YouTube"
    media_exts = VIDEO_EXTS | AUDIO_EXTS
    if yt_dir.exists():
        for f in yt_dir.iterdir():
            if f.is_file() and not f.name.startswith(".") and ".syncthing." not in f.name and f.suffix.lower() in media_exts:
                loose_videos += 1

    loose_books = 0
    buecher_dir = media_root / "Buecher"
    if buecher_dir.exists():
        for f in buecher_dir.iterdir():
            if f.name.startswith(".") or ".syncthing." in f.name:
                continue
            if f.is_file() and f.suffix.lower() in BOOK_EXTS:
                loose_books += 1
            elif f.is_dir() and f.name not in BOOK_GENRES:
                if any(e.is_file() and e.suffix.lower() in BOOK_EXTS for e in f.iterdir()):
                    loose_books += 1

    return {"videos": loose_videos, "books": loose_books}


def find_orphan_sidecars(media_root: Path) -> List[Path]:
    yt_dir = media_root / "YouTube"
    orphans: List[Path] = []
    if not yt_dir.exists():
        return orphans

    media_exts = VIDEO_EXTS | AUDIO_EXTS
    for root, dirs, files in os.walk(yt_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        root_path = Path(root)
        media_stems = set()
        candidates: List[Path] = []
        for fn in files:
            if fn.startswith(".") or ".syncthing." in fn:
                continue
            p = root_path / fn
            ext = p.suffix.lower()
            if ext in media_exts:
                media_stems.add(p.stem)
            elif ext in ORPHAN_CLEAN_EXTS and fn.lower() not in ("cover.jpg", "folder.jpg", "poster.jpg"):
                candidates.append(p)
        for c in candidates:
            if c.stem not in media_stems:
                orphans.append(c)
    return orphans


def clean_orphan_sidecars(media_root: Path) -> Dict[str, int]:
    orphans = find_orphan_sidecars(media_root)
    removed = 0
    freed_bytes = 0
    for p in orphans:
        try:
            freed_bytes += p.stat().st_size
            p.unlink(missing_ok=True)
            removed += 1
        except OSError:
            pass
    return {"removed": removed, "freed_bytes": freed_bytes}


def list_video_folders(media_root: Path) -> List[str]:
    yt_dir = media_root / "YouTube"
    found = set()
    if yt_dir.exists():
        for entry in yt_dir.iterdir():
            if entry.is_dir() and not entry.name.startswith(".") and entry.name != YOUTUBE_AUDIO_CATEGORY:
                found.add(entry.name)
    ordered = [c for c in VIDEO_CATEGORIES if c in found]
    extras = sorted(found - set(ordered))
    return ordered + extras
