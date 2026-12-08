#!/usr/bin/env python3
"""Dauerhafte Bibliothek auf dem Laptop per Hardlinks (0 Bytes extra Speicher).

Spiegelt geschützte Kategorien aus ~/Medien/YouTube/<Ordner>/ (Standard: Studyflix)
per Hardlink nach ~/Medien/Bibliothek/<Ordner>/. Löscht NIEMALS in ~/Medien/Bibliothek/:
wenn du Videos am Handy in OfflineMedia abhakst und löschst, bleibt deine
Bibliothek am Laptop komplett erhalten.

Aufruf:
  bibliothek-sync.py sync               # Neue Dateien dauerhaft sichern (Timer)
  bibliothek-sync.py restore [Ordner]   # Archivierte Dateien wieder aufs Handy verlinken
  bibliothek-sync.py status             # Bestand anzeigen
"""
import argparse
import os
import re
import shutil
import time
from pathlib import Path

MEDIEN_DIR = Path(os.environ.get("MEDIEN_DIR", str(Path.home() / "Medien"))).expanduser()
YT_ROOT = MEDIEN_DIR / "YouTube"
BIB_ROOT = MEDIEN_DIR / "Bibliothek"
DEFAULT_FOLDERS = ["Studyflix"]

MEDIA_EXTS = {".mp4", ".mkv", ".webm", ".m4v", ".mov", ".m4a", ".mp3", ".opus"}
SIDECAR_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
YTDLP_FRAG_RE = re.compile(r"\.f\d+\.(mp4|webm|m4a)$", re.IGNORECASE)
TEMP_SUFFIXES = (".part", ".ytdl", ".tmp", ".trickplay", ".nfo")


def is_ready(p: Path, exts: set[str], min_age: float = 15.0) -> bool:
    name = p.name
    if name.startswith("."):
        return False
    low = name.lower()
    if low.endswith(TEMP_SUFFIXES) or ".temp." in low or YTDLP_FRAG_RE.search(low):
        return False
    if p.suffix.lower() not in exts:
        return False
    try:
        st = p.stat()
        return st.st_size > 0 and (min_age <= 0 or time.time() - st.st_mtime >= min_age)
    except OSError:
        return False


def link_file(src: Path, dst: Path) -> bool:
    if dst.exists():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)
    except OSError as exc:
        if exc.errno == 18:
            shutil.copy2(src, dst)
        else:
            raise
    return True


def sync_folder(folder: str) -> int:
    src_dir = YT_ROOT / folder
    dst_dir = BIB_ROOT / folder
    src_dir.mkdir(parents=True, exist_ok=True)
    dst_dir.mkdir(parents=True, exist_ok=True)

    added = 0
    for root, dirs, files in os.walk(src_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        rp = Path(root)
        for fn in sorted(files):
            p = rp / fn
            if not is_ready(p, MEDIA_EXTS):
                continue
            rel = p.relative_to(src_dir)
            if link_file(p, dst_dir / rel):
                added += 1
            for ext in SIDECAR_EXTS:
                sc = p.with_suffix(ext)
                if sc.is_file():
                    link_file(sc, (dst_dir / rel).with_suffix(ext))
    return added


def restore_folder(folder: str) -> int:
    src_dir = BIB_ROOT / folder
    dst_dir = YT_ROOT / folder
    if not src_dir.is_dir():
        return 0
    dst_dir.mkdir(parents=True, exist_ok=True)
    restored = 0
    for root, dirs, files in os.walk(src_dir):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        rp = Path(root)
        for fn in sorted(files):
            p = rp / fn
            if not is_ready(p, MEDIA_EXTS, min_age=0.0):
                continue
            rel = p.relative_to(src_dir)
            if link_file(p, dst_dir / rel):
                restored += 1
            for ext in SIDECAR_EXTS:
                sc = p.with_suffix(ext)
                if sc.is_file():
                    link_file(sc, (dst_dir / rel).with_suffix(ext))
    return restored


def count_media(root: Path) -> int:
    if not root.is_dir():
        return 0
    n = 0
    for _, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in files:
            if not fn.startswith(".") and Path(fn).suffix.lower() in MEDIA_EXTS:
                n += 1
    return n


def main() -> int:
    p = argparse.ArgumentParser(description="Dauerhafte Laptop-Bibliothek per Hardlinks")
    sub = p.add_subparsers(dest="cmd", required=True)
    p_sync = sub.add_parser("sync")
    p_sync.add_argument("folders", nargs="*", default=DEFAULT_FOLDERS)
    p_res = sub.add_parser("restore")
    p_res.add_argument("folders", nargs="*", default=DEFAULT_FOLDERS)
    p_st = sub.add_parser("status")
    p_st.add_argument("folders", nargs="*", default=DEFAULT_FOLDERS)
    args = p.parse_args()

    if args.cmd == "sync":
        total = sum(sync_folder(f) for f in args.folders)
        if total:
            print(f"Bibliothek gesichert: +{total} Datei(en) (0 Bytes extra Speicher)")
    elif args.cmd == "restore":
        total = sum(restore_folder(f) for f in args.folders)
        print(f"Aus Bibliothek aufs Handy verlinkt: +{total} Datei(en)")
    elif args.cmd == "status":
        for f in args.folders:
            print(f"• {f}: {count_media(BIB_ROOT / f)} dauerhaft in Bibliothek | {count_media(YT_ROOT / f)} aktuell im YouTube-Sync")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
