#!/usr/bin/env python3
"""Lädt Studyflix-Videos direkt von studyflix.de in deine dauerhafte Bibliothek.

100 % unabhängig von YouTube (keine YouTube-Rate-Limits, kein MeTube-Stau):
- Speichert dauerhaft als H.264/AAC-MP4 + JPG-Cover in:
    ~/Medien/Bibliothek/Studyflix/<Fach>/<Nr> - <Titel>.mp4
  in der didaktischen Reihenfolge von studyflix.de (ohne [sf-XXXX]-Kürzel im Namen).
- Verlinkt zusätzlich per Hardlink (0 Bytes extra Speicher) nach:
    ~/Medien/YouTube/Studyflix/<Fach>/<Nr> - <Titel>.mp4
  damit OfflineMedia pro Fach eigene Kästchen und Kapitel in Lehrplan-Reihenfolge zeigt.
  Löscht du ein Video am Handy, bleibt es in ~/Medien/Bibliothek/Studyflix/ erhalten!

Aufruf:
  studyflix-bibliothek.py list
  studyflix-bibliothek.py download anatomie neurobiologie [--limit N] [--no-phone]
  studyflix-bibliothek.py restore [anatomie neurobiologie ...]
  studyflix-bibliothek.py reorganize
"""
import argparse
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

MEDIEN_DIR = Path(os.environ.get("MEDIEN_DIR", str(Path.home() / "Medien"))).expanduser()
BIB_ROOT = MEDIEN_DIR / "Bibliothek" / "Studyflix"
YT_ROOT = MEDIEN_DIR / "YouTube" / "Studyflix"
STATE_FILE = BIB_ROOT / ".phone-linked.json"
META_NAME = ".studyflix-meta.json"
PROGRESS_FILE = BIB_ROOT / ".download-progress.json"  # vom Media-Cockpit gelesen
BIB_META_FILE = BIB_ROOT / META_NAME
YT_META_FILE = YT_ROOT / META_NAME

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"

TOPICS = {
    "anatomie": ("Physiologie & Anatomie", "https://studyflix.de/biologie/thema/physiologie-und-anatomie-536"),
    "neurobiologie": ("Neurobiologie", "https://studyflix.de/biologie/thema/neurobiologie-321"),
    "zellbiologie": ("Zellbiologie", "https://studyflix.de/biologie/thema/zellbiologie-173"),
    "genetik": ("Genetik", "https://studyflix.de/biologie/thema/genetik-172"),
    "vererbung": ("Vererbung", "https://studyflix.de/biologie/thema/vererbung-388"),
    "evolution": ("Evolutionsbiologie", "https://studyflix.de/biologie/thema/evolutionsbiologie-389"),
    "psychologie": ("Psychologie", "https://studyflix.de/biologie/thema/psychologie-318"),
}

SF_ID_SUFFIX_RE = re.compile(r"\s*\[sf-(\d+)\]\s*$")
ORDER_PREFIX_RE = re.compile(r"^\d{2,3}\s*-\s*")


def ffmpeg_cmd() -> list[str]:
    if shutil.which("ffmpeg"):
        return ["ffmpeg"]
    return ["flatpak", "run", "--filesystem=home", "--share=network", "--command=ffmpeg", "org.gnome.Platform//50"]


def fetch_text(url: str, timeout: int = 15) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "de-DE,de;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "ignore")


def sanitize_filename(name: str) -> str:
    s = html_lib.unescape(name).strip()
    s = re.sub(r"\s*[•·|]\s*.*$", "", s).strip()
    s = SF_ID_SUFFIX_RE.sub("", s).strip()
    s = s.replace("?", "")
    s = re.sub(r'[/\\:*"<>|]+', " - ", s)
    s = re.sub(r"\s+", " ", s).strip(" .-")
    return s[:100] or "Studyflix Video"


def clean_base_title(stem: str) -> str:
    s = SF_ID_SUFFIX_RE.sub("", stem).strip()
    s = ORDER_PREFIX_RE.sub("", s).strip()
    return sanitize_filename(s)


def format_video_stem(order: int, total: int, title: str) -> str:
    width = max(2, len(str(max(total, 1))))
    return f"{order:0{width}d} - {sanitize_filename(title)}"


def extract_video_info(page_url: str) -> dict | None:
    page = fetch_text(page_url)
    unesc = html_lib.unescape(page)

    m_m3u8 = re.search(r"https://videos\.studyflix\.de/video_\d+/\d+/\d+\.m3u8", unesc)
    if not m_m3u8:
        return None
    m3u8_url = m_m3u8.group(0)

    m_id = re.search(r"video_(\d+)", m3u8_url)
    m_pid = re.search(r"-(\d+)$", page_url)
    sf_id = m_id.group(1) if m_id else (m_pid.group(1) if m_pid else "")

    m_h1 = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S)
    m_title = re.search(r"<title[^>]*>(.*?)</title>", page, re.S)
    raw_title = re.sub(r"<[^>]+>", "", m_h1.group(1)) if m_h1 else (m_title.group(1) if m_title else f"Studyflix {sf_id}")
    title = sanitize_filename(raw_title)

    m_poster = re.search(r'"poster_url"\s*:\s*"(https://[^"]+)"', unesc)
    poster_url = m_poster.group(1) if m_poster else ""

    return {"id": sf_id, "title": title, "m3u8": m3u8_url, "poster": poster_url, "url": page_url}


def load_linked() -> set[str]:
    if not STATE_FILE.is_file():
        return set()
    try:
        return set(json.loads(STATE_FILE.read_text(encoding="utf-8")).get("ids", []))
    except Exception:
        return set()


def save_linked(ids: set[str]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"ids": sorted(ids)}, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE_FILE)


def load_meta() -> dict[str, dict]:
    if not BIB_META_FILE.is_file():
        return {}
    try:
        data = json.loads(BIB_META_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_meta(meta: dict[str, dict], sync_phone: bool = True) -> None:
    payload = json.dumps(meta, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    BIB_META_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = BIB_META_FILE.with_suffix(".json.tmp")
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(BIB_META_FILE)
    if sync_phone and YT_ROOT.is_dir():
        yt_tmp = YT_META_FILE.with_suffix(".json.tmp")
        yt_tmp.write_text(payload, encoding="utf-8")
        yt_tmp.replace(YT_META_FILE)


def hardlink(src: Path, dst: Path) -> bool:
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


def download_poster_jpg(poster_url: str, dst_jpg: Path, ff: list[str], fallback_mp4: Path | None = None) -> bool:
    if dst_jpg.exists():
        return True
    tmp_in = dst_jpg.with_name(dst_jpg.stem + ".poster.tmp")
    tmp_out = dst_jpg.with_name(dst_jpg.stem + ".tmp.jpg")
    if poster_url:
        try:
            req = urllib.request.Request(poster_url, headers={"User-Agent": UA})
            tmp_in.write_bytes(urllib.request.urlopen(req, timeout=15).read())
            res = subprocess.run(
                ff + ["-y", "-loglevel", "error", "-i", str(tmp_in), "-frames:v", "1", "-q:v", "3", str(tmp_out)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=30,
            )
            if res.returncode == 0 and tmp_out.is_file() and tmp_out.stat().st_size > 1000:
                tmp_out.replace(dst_jpg)
                return True
        except Exception:
            pass
        finally:
            tmp_in.unlink(missing_ok=True)
            tmp_out.unlink(missing_ok=True)
    if fallback_mp4 and fallback_mp4.is_file():
        try:
            res = subprocess.run(
                ff + ["-y", "-loglevel", "error", "-ss", "5", "-i", str(fallback_mp4), "-frames:v", "1", "-q:v", "3", str(tmp_out)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=30,
            )
            if res.returncode == 0 and tmp_out.is_file() and tmp_out.stat().st_size > 1000:
                tmp_out.replace(dst_jpg)
                return True
        except Exception:
            pass
        finally:
            tmp_out.unlink(missing_ok=True)
    return False


def download_hls_mp4(m3u8_url: str, dst_mp4: Path, ff: list[str]) -> bool:
    tmp_mp4 = dst_mp4.with_suffix(".mp4.tmp")
    tmp_mp4.unlink(missing_ok=True)
    try:
        res = subprocess.run(
            ff + [
                "-y", "-loglevel", "error",
                "-user_agent", UA,
                "-i", m3u8_url,
                "-c", "copy",
                "-bsf:a", "aac_adtstoasc",
                "-movflags", "+faststart",
                "-f", "mp4",
                str(tmp_mp4),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=180,
        )
        if res.returncode == 0 and tmp_mp4.is_file() and tmp_mp4.stat().st_size > 50_000:
            tmp_mp4.replace(dst_mp4)
            return True
        err = res.stderr.decode("utf-8", "ignore").strip()
        print(f"  ffmpeg Fehler: {err[:180]}", file=sys.stderr)
    except Exception as exc:
        print(f"  Download-Fehler: {exc}", file=sys.stderr)
    finally:
        tmp_mp4.unlink(missing_ok=True)
    return False


def list_topic_entries(topic_url: str, fallback_section: str = "") -> list[dict]:
    """Liest alle Videos eines Themas in exakter Studyflix-Lehrplan-Reihenfolge inkl. Kapitel."""
    raw = fetch_text(topic_url)
    m_subj = re.search(r"studyflix\.de/([a-z-]+)/thema/", topic_url)
    subj_pat = re.escape(m_subj.group(1)) if m_subj else r"[a-z-]+"
    token_re = re.compile(
        rf'(<h[23][^>]*>.*?</h[23]>|href="(/{subj_pat}/[a-z0-9-]+-(\d+))")',
        re.S,
    )

    entries: list[dict] = []
    seen: set[str] = set()
    cur_section = fallback_section
    for m in token_re.finditer(raw):
        tok = m.group(0)
        if tok.startswith("<h"):
            txt = re.sub(r"<[^>]+>", "", html_lib.unescape(tok)).strip()
            if txt:
                cur_section = txt
        else:
            href, vid = m.group(2), m.group(3)
            if "/thema/" in href or href in seen:
                continue
            seen.add(href)
            entries.append({
                "order": len(entries) + 1,
                "id": vid,
                "path": href,
                "url": "https://studyflix.de" + href,
                "section": cur_section or fallback_section,
            })
    return entries


def find_existing_id_map(meta: dict[str, dict] | None = None) -> dict[str, Path]:
    found: dict[str, Path] = {}
    if not BIB_ROOT.is_dir():
        return found
    if meta:
        for rel, entry in meta.items():
            sf_id = str(entry.get("id") or "")
            p = BIB_ROOT / rel
            if sf_id and p.is_file():
                found[sf_id] = p
    for p in BIB_ROOT.rglob("*.mp4"):
        if p.parent == BIB_ROOT:
            continue
        m = SF_ID_SUFFIX_RE.search(p.stem)
        if m:
            found.setdefault(m.group(1), p)
    return found


def cmd_list(_args) -> int:
    for key, (label, url) in TOPICS.items():
        try:
            n = len(list_topic_entries(url, fallback_section=label))
        except Exception:
            n = -1
        print(f"  {key:<15} {label:<24} ({n} Videos)")
    return 0


def write_progress(done: int, total: int, current: str) -> None:
    try:
        PROGRESS_FILE.write_text(json.dumps(
            {"done": done, "total": total, "current": current, "updated": time.time()}, ensure_ascii=False))
    except OSError:
        pass


def cmd_download(args) -> int:
    ff = ffmpeg_cmd()
    BIB_ROOT.mkdir(parents=True, exist_ok=True)
    YT_ROOT.mkdir(parents=True, exist_ok=True)
    meta = load_meta()
    existing = find_existing_id_map(meta)
    linked = load_linked()

    seen_urls: set[str] = set()
    queue: list[tuple[str, int, dict]] = []
    for key in args.topics:
        if key not in TOPICS:
            print(f"Unbekanntes Thema: {key} (verfügbar: {', '.join(TOPICS)})", file=sys.stderr)
            return 1
        label, url = TOPICS[key]
        entries = list_topic_entries(url, fallback_section=label)
        topic_total = len(entries)
        for entry in entries:
            full = entry["url"]
            if full not in seen_urls:
                seen_urls.add(full)
                queue.append((label, topic_total, entry))

    if args.limit and args.limit > 0:
        queue = queue[: args.limit]

    ok = skipped = failed = 0
    total = len(queue)
    for idx, (label, topic_total, entry) in enumerate(queue, 1):
        write_progress(idx - 1, total, label)
        page_url = entry["url"]
        pid = entry["id"]
        order = entry["order"]
        section = entry["section"]

        if pid and pid in existing:
            skipped += 1
            src = existing[pid]
            rel = src.relative_to(BIB_ROOT).as_posix()
            if rel not in meta:
                meta[rel] = {
                    "id": pid,
                    "topic": src.parent.name,
                    "section": section,
                    "order": order,
                    "title": clean_base_title(src.stem),
                }
            if not args.no_phone and pid not in linked:
                dst = YT_ROOT / src.relative_to(BIB_ROOT)
                hardlink(src, dst)
                if src.with_suffix(".jpg").is_file():
                    hardlink(src.with_suffix(".jpg"), dst.with_suffix(".jpg"))
                linked.add(pid)
            continue

        try:
            info = extract_video_info(page_url)
        except Exception as exc:
            print(f"[{idx}/{total}] Fehler bei {page_url}: {exc}", file=sys.stderr, flush=True)
            failed += 1
            continue

        if not info:
            failed += 1
            continue

        sf_id = info["id"] or pid
        if sf_id in existing:
            skipped += 1
            continue

        fname = format_video_stem(order, topic_total, info["title"])
        topic_dir = BIB_ROOT / label
        topic_dir.mkdir(parents=True, exist_ok=True)
        dst_mp4 = topic_dir / f"{fname}.mp4"
        dst_jpg = topic_dir / f"{fname}.jpg"

        if download_hls_mp4(info["m3u8"], dst_mp4, ff):
            download_poster_jpg(info["poster"], dst_jpg, ff, fallback_mp4=dst_mp4)
            existing[sf_id] = dst_mp4
            if pid:
                existing[pid] = dst_mp4
            rel = dst_mp4.relative_to(BIB_ROOT).as_posix()
            meta[rel] = {
                "id": sf_id,
                "topic": label,
                "section": section,
                "order": order,
                "title": info["title"],
            }
            if not args.no_phone:
                yt_mp4 = YT_ROOT / label / dst_mp4.name
                hardlink(dst_mp4, yt_mp4)
                if dst_jpg.is_file():
                    hardlink(dst_jpg, yt_mp4.with_suffix(".jpg"))
                linked.add(sf_id)
                if pid:
                    linked.add(pid)
                save_linked(linked)
            save_meta(meta, sync_phone=not args.no_phone)
            mb = dst_mp4.stat().st_size / (1024 * 1024)
            ok += 1
            print(f"[{idx}/{total}] ✓ {label} / {fname} ({mb:.1f} MB)", flush=True)
        else:
            failed += 1
        time.sleep(0.8)

    PROGRESS_FILE.unlink(missing_ok=True)
    save_linked(linked)
    save_meta(meta, sync_phone=True)
    print(f"\nFertig: {ok} neu geladen, {skipped} schon vorhanden, {failed} fehlgeschlagen.")
    return 0


def cmd_reorganize(args) -> int:
    """Sortiert bestehende Studyflix-Videos nach Fach & Lehrplan-Reihenfolge und entfernt [sf-XXXX]."""
    if not BIB_ROOT.is_dir():
        print("Keine Studyflix-Bibliothek gefunden.", file=sys.stderr)
        return 1

    YT_ROOT.mkdir(parents=True, exist_ok=True)
    old_meta = load_meta()
    linked = load_linked()

    # 1. Sammle Inodes aller aktuell vorhandenen Dateien in Unterordnern & auf dem Handy
    sub_inodes: set[int] = set()
    for d in BIB_ROOT.iterdir():
        if d.is_dir() and not d.name.startswith("."):
            for f in d.iterdir():
                if f.is_file():
                    sub_inodes.add(f.stat().st_ino)

    phone_inodes: set[int] = set()
    for root, dirs, files in os.walk(YT_ROOT):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        rp = Path(root)
        for fn in files:
            if fn.startswith("."):
                continue
            p = rp / fn
            try:
                phone_inodes.add(p.stat().st_ino)
            except OSError:
                pass

    # 2. Lose Duplikate direkt in Bibliothek/Studyflix/ entfernen (entstanden durch flaches YouTube/Studyflix)
    removed_bib_dupes = 0
    for f in list(BIB_ROOT.iterdir()):
        if f.is_file() and not f.name.startswith(".") and f.stat().st_ino in sub_inodes:
            f.unlink()
            removed_bib_dupes += 1

    # 3. Flache Hardlinks in YouTube/Studyflix/ entfernen (werden sofort sauber in <Fach>/ neu verlinkt)
    removed_yt_flat = 0
    for f in list(YT_ROOT.iterdir()):
        if f.is_file() and not f.name.startswith(".") and f.stat().st_ino in sub_inodes:
            f.unlink()
            removed_yt_flat += 1

    # 4. Pro Fach-Ordner: Studyflix-Reihenfolge & Kapitel holen, umbenennen, sauber nach YouTube/Studyflix/<Fach>/ verlinken
    url_by_label = {label: url for label, url in TOPICS.values()}
    new_meta: dict[str, dict] = {}
    renamed_total = 0
    linked_total = 0

    for topic_dir in sorted(d for d in BIB_ROOT.iterdir() if d.is_dir() and not d.name.startswith(".")):
        label = topic_dir.name
        mp4s = sorted(topic_dir.glob("*.mp4"))
        if not mp4s:
            continue

        # Lokale Dateien nach sf-ID indexieren (aus Dateiname [sf-XXXX] oder bestehendem .studyflix-meta.json)
        local_by_id: dict[str, Path] = {}
        for mp4 in mp4s:
            rel = mp4.relative_to(BIB_ROOT).as_posix()
            sf_id = ""
            m = SF_ID_SUFFIX_RE.search(mp4.stem)
            if m:
                sf_id = m.group(1)
            elif rel in old_meta and old_meta[rel].get("id"):
                sf_id = str(old_meta[rel]["id"])
            if sf_id:
                local_by_id[sf_id] = mp4

        entries: list[dict] = []
        if label in url_by_label:
            try:
                entries = list_topic_entries(url_by_label[label], fallback_section=label)
            except Exception as exc:
                print(f"Warnung: Konnte Reihenfolge für {label} nicht laden ({exc}), nutze lokale Reihenfolge.", file=sys.stderr)

        ordered_items: list[tuple[Path, str, str, int]] = []  # (path, sf_id, section, order)
        used_paths: set[Path] = set()
        for entry in entries:
            sf_id = entry["id"]
            p = local_by_id.get(sf_id)
            if p and p not in used_paths:
                used_paths.add(p)
                ordered_items.append((p, sf_id, entry["section"], len(ordered_items) + 1))

        # Falls einzelne lokale Videos nicht auf der Themenseite standen, hinten anhängen
        for mp4 in mp4s:
            if mp4 not in used_paths:
                rel = mp4.relative_to(BIB_ROOT).as_posix()
                m = SF_ID_SUFFIX_RE.search(mp4.stem)
                sf_id = m.group(1) if m else str(old_meta.get(rel, {}).get("id") or "")
                sec = str(old_meta.get(rel, {}).get("section") or label)
                ordered_items.append((mp4, sf_id, sec, len(ordered_items) + 1))

        topic_total = len(ordered_items)
        yt_topic_dir = YT_ROOT / label
        yt_topic_dir.mkdir(parents=True, exist_ok=True)

        # Alte Dateien im YouTube/<Fach>-Ordner merken, die gleich ersetzt werden
        expected_yt_names: set[str] = set()
        # Zweistufiges Umbenennen verhindert Kollisionen, falls sich Nummern tauschen
        staged: list[tuple[Path, Path, str, str, int, str, bool]] = []
        for mp4, sf_id, section, order in ordered_items:
            base_title = clean_base_title(mp4.stem)
            new_stem = format_video_stem(order, topic_total, base_title)
            target_mp4 = topic_dir / f"{new_stem}.mp4"
            on_phone = args.restore_all or (mp4.stat().st_ino in phone_inodes)
            staged.append((mp4, target_mp4, sf_id, section, order, base_title, on_phone))

        # Falls Ziel bereits durch andere Quelldatei belegt ist, zuerst temporär umbenennen
        tmp_moves: list[tuple[Path, Path, str, str, int, str, bool]] = []
        for idx_s, (src_mp4, target_mp4, sf_id, section, order, base_title, on_phone) in enumerate(staged):
            if src_mp4 == target_mp4:
                tmp_moves.append((src_mp4, target_mp4, sf_id, section, order, base_title, on_phone))
                continue
            tmp_mp4 = topic_dir / f".reorg-{idx_s:04d}.mp4"
            src_jpg = src_mp4.with_suffix(".jpg")
            tmp_jpg = tmp_mp4.with_suffix(".jpg")
            src_mp4.rename(tmp_mp4)
            if src_jpg.is_file():
                src_jpg.rename(tmp_jpg)
            tmp_moves.append((tmp_mp4, target_mp4, sf_id, section, order, base_title, on_phone))

        for cur_mp4, target_mp4, sf_id, section, order, base_title, on_phone in tmp_moves:
            if cur_mp4 != target_mp4:
                cur_jpg = cur_mp4.with_suffix(".jpg")
                cur_mp4.rename(target_mp4)
                if cur_jpg.is_file():
                    cur_jpg.rename(target_mp4.with_suffix(".jpg"))
                renamed_total += 1

            rel = target_mp4.relative_to(BIB_ROOT).as_posix()
            new_meta[rel] = {
                "id": sf_id,
                "topic": label,
                "section": section,
                "order": order,
                "title": base_title,
            }

            if on_phone:
                yt_mp4 = yt_topic_dir / target_mp4.name
                yt_jpg = yt_mp4.with_suffix(".jpg")
                expected_yt_names.add(yt_mp4.name)
                if hardlink(target_mp4, yt_mp4):
                    linked_total += 1
                if target_mp4.with_suffix(".jpg").is_file():
                    expected_yt_names.add(yt_jpg.name)
                    hardlink(target_mp4.with_suffix(".jpg"), yt_jpg)
                if sf_id:
                    linked.add(sf_id)

        # Veraltete Hardlinks im YouTube/<Fach>-Ordner aufräumen
        for old_f in list(yt_topic_dir.iterdir()):
            if old_f.is_file() and not old_f.name.startswith(".") and old_f.name not in expected_yt_names:
                old_f.unlink()

        print(f"✓ {label}: {topic_total} Videos in Lehrplan-Reihenfolge ({len(set(x[3] for x in tmp_moves))} Kapitel)")

    save_linked(linked)
    save_meta(new_meta, sync_phone=True)
    print(
        f"\nReorganisation fertig: {renamed_total} umbenannt, {linked_total} im Handy-Ordner verlinkt, "
        f"{removed_bib_dupes} Bibliothek-Duplikate & {removed_yt_flat} flache Handy-Links bereinigt."
    )
    return 0


def cmd_restore(args) -> int:
    YT_ROOT.mkdir(parents=True, exist_ok=True)
    folders = [TOPICS[k][0] for k in args.topics if k in TOPICS] if args.topics else None
    restored = 0
    for mp4 in sorted(BIB_ROOT.rglob("*.mp4")):
        if mp4.parent == BIB_ROOT:
            continue
        if folders and mp4.parent.name not in folders:
            continue
        rel = mp4.relative_to(BIB_ROOT)
        if hardlink(mp4, YT_ROOT / rel):
            restored += 1
        jpg = mp4.with_suffix(".jpg")
        if jpg.is_file():
            hardlink(jpg, (YT_ROOT / rel).with_suffix(".jpg"))
    meta = load_meta()
    if meta:
        save_meta(meta, sync_phone=True)
    print(f"Aus Studyflix-Bibliothek aufs Handy verlinkt: +{restored} Video(s)")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Studyflix-Bibliothek direkt von studyflix.de laden")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="Verfügbare Biologie-Themen auflisten").set_defaults(func=cmd_list)

    p_dl = sub.add_parser("download", help="Themen in ~/Medien/Bibliothek/Studyflix laden")
    p_dl.add_argument("topics", nargs="+", choices=list(TOPICS.keys()))
    p_dl.add_argument("--limit", type=int, default=0, help="Max. Anzahl Videos")
    p_dl.add_argument("--no-phone", action="store_true", help="Nur auf Laptop speichern, nicht aufs Handy verlinken")
    p_dl.set_defaults(func=cmd_download)

    p_res = sub.add_parser("restore", help="Archivierte Videos wieder nach ~/Medien/YouTube/Studyflix/<Fach> verlinken")
    p_res.add_argument("topics", nargs="*")
    p_res.set_defaults(func=cmd_restore)

    p_reorg = sub.add_parser("reorganize", help="Bestehende Videos nach Fach & Lehrplan-Reihenfolge sortieren und [sf-XXXX] entfernen")
    p_reorg.add_argument("--restore-all", action="store_true", help="Alle Bibliothek-Videos wieder ins Handy-Verzeichnis verlinken")
    p_reorg.set_defaults(func=cmd_reorganize)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
