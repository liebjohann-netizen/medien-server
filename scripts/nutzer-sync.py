#!/usr/bin/env python3
"""Mehrnutzer-Verteilung per Hardlinks + Syncthing (0 Bytes extra Speicher auf ext4).

Legt für jeden Nutzer eigene Ordner unter ~/Medien/Nutzer/<name>/ an, spiegelt
ausgewählte Medien per Hardlink hinein und merkt sich ausgelieferte Dateien in
.delivered.json, sodass vom Nutzer gelöschte Videos nie wieder auftauchen.

Aufruf:
  nutzer-sync.py add <name> [--device-id ID] [--all | --categories "Dokus,Serien"] [--buecher] [--empty]
  nutzer-sync.py set <name> [--device-id ID] [--all | --categories "..." | --no-categories] [--buecher/--no-buecher] [--seed-existing]
  nutzer-sync.py send <name> <suchbegriff-oder-pfad> [--force]
  nutzer-sync.py sync [name]
  nutzer-sync.py status
  nutzer-sync.py remove <name> [--delete-files]
"""
import argparse
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

MEDIEN_DIR = Path(os.environ.get("MEDIEN_DIR", str(Path.home() / "Medien"))).expanduser()
NUTZER_ROOT = MEDIEN_DIR / "Nutzer"
CONFIG_PATH = NUTZER_ROOT / "nutzer.json"
SCRIPT_DIR = Path(__file__).resolve().parent
ST_CONFIG_XML = SCRIPT_DIR.parent / "data" / "syncthing" / "config.xml"
ST_API = os.environ.get("SYNCTHING_URL", "http://127.0.0.1:8384")
ST_CONTAINER_MEDIEN = "/var/syncthing/Medien"

VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".m4v", ".mov", ".m4a", ".mp3", ".opus"}
AUDIO_EXTS = {".mp3", ".m4a", ".m4b", ".opus", ".ogg", ".flac", ".wav", ".aac"}
BOOK_EXTS = {".epub", ".pdf", ".cbz", ".cbr", ".mobi"}

YT_ID_RE = re.compile(r"\[([\w-]{11})\]$")
YTDLP_FRAG_RE = re.compile(r"\.f\d+\.(mp4|webm|m4a)$", re.IGNORECASE)
TEMP_SUFFIXES = (".part", ".ytdl", ".tmp", ".trickplay", ".nfo")

SECTIONS = {
    "youtube": {
        "dir": "YouTube",
        "exts": VIDEO_EXTS,
        "label": "YouTube",
        "stignore": ".tmp\n.metube\n.trash\n*.part\n*.ytdl\n*.nfo\n*.trickplay\n.offlinemedia-events.json\n",
    },
    "buecher": {
        "dir": "Buecher",
        "exts": BOOK_EXTS,
        "label": "Buecher",
        "stignore": ".tmp\n*.part\n",
    },
    "podcasts": {
        "dir": "Podcasts",
        "exts": AUDIO_EXTS,
        "label": "Podcasts",
        "stignore": ".tmp\n*.part\n",
    },
    "hoerbuecher": {
        "dir": "Hoerbuecher",
        "exts": AUDIO_EXTS,
        "label": "Hoerbuecher",
        "stignore": ".tmp\n*.part\n",
    },
}


def slugify(name: str) -> str:
    s = name.strip().lower()
    s = s.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    s = re.sub(r"[^a-z0-9_-]+", "-", s).strip("-")
    if not s:
        raise ValueError(f"Ungültiger Nutzername: {name!r}")
    return s


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        return {"users": {}}
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def save_config(cfg: dict) -> None:
    NUTZER_ROOT.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(CONFIG_PATH)


def delivered_path(slug: str) -> Path:
    return NUTZER_ROOT / slug / ".delivered.json"


def load_delivered(slug: str) -> set[str]:
    p = delivered_path(slug)
    if not p.exists():
        return set()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return set(data.get("keys", []))
    except Exception:
        return set()


def save_delivered(slug: str, keys: set[str]) -> None:
    p = delivered_path(slug)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"keys": sorted(keys)}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(p)


def canonical_key(section: str, rel: Path) -> str:
    if section == "youtube":
        stem = rel.stem
        m = YT_ID_RE.search(stem)
        if m:
            return f"yt:{m.group(1)}"
        norm_stem = stem.removeprefix("() ").strip()
        parent = "" if str(rel.parent) == "." else str(rel.parent) + "/"
        return f"file:youtube/{parent}{norm_stem}"
    return f"file:{section}/{rel.as_posix()}"


def is_ready_media(path: Path, exts: set[str], min_age_sec: float = 15.0) -> bool:
    name = path.name
    if name.startswith("."):
        return False
    lower = name.lower()
    if lower.endswith(TEMP_SUFFIXES) or ".temp." in lower or YTDLP_FRAG_RE.search(lower):
        return False
    if path.suffix.lower() not in exts:
        return False
    try:
        st = path.stat()
        if st.st_size <= 0:
            return False
        if min_age_sec > 0 and (time.time() - st.st_mtime) < min_age_sec:
            return False
    except OSError:
        return False
    return True


def ensure_section_dir(slug: str, section: str) -> Path:
    sec = SECTIONS[section]
    target = NUTZER_ROOT / slug / sec["dir"]
    target.mkdir(parents=True, exist_ok=True)
    nomedia = target / ".nomedia"
    if not nomedia.exists():
        nomedia.touch()
    stignore = target / ".stignore"
    if not stignore.exists():
        stignore.write_text(sec["stignore"], encoding="utf-8")
    return target


def hardlink_or_copy(src: Path, dst: Path) -> bool:
    if dst.exists():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)
    except OSError as exc:
        if exc.errno == 18:  # EXDEV
            shutil.copy2(src, dst)
        else:
            raise
    return True


def link_companion_thumb(src_media: Path, dst_media: Path) -> None:
    src_jpg = src_media.with_suffix(".jpg")
    if src_jpg.is_file():
        dst_jpg = dst_media.with_suffix(".jpg")
        if not dst_jpg.exists():
            try:
                hardlink_or_copy(src_jpg, dst_jpg)
            except OSError:
                pass


def category_matches(rel: Path, wanted: list[str]) -> bool:
    if not wanted:
        return False
    if "*" in wanted:
        return True
    wanted_norm = {w.strip().lower() for w in wanted if w.strip()}
    if len(rel.parts) == 1:
        return "unsortiert" in wanted_norm
    return rel.parts[0].lower() in wanted_norm


def iter_source_files(section: str, min_age_sec: float = 15.0):
    src_root = MEDIEN_DIR / SECTIONS[section]["dir"]
    if not src_root.is_dir():
        return
    exts = SECTIONS[section]["exts"]
    for root, dirs, files in os.walk(src_root):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        root_p = Path(root)
        for fname in sorted(files):
            p = root_p / fname
            if is_ready_media(p, exts, min_age_sec=min_age_sec):
                yield p, p.relative_to(src_root)


def refresh_books_meta(slug: str) -> None:
    src = MEDIEN_DIR / "Buecher" / ".books-meta.json"
    dst = NUTZER_ROOT / slug / "Buecher" / ".books-meta.json"
    if not src.is_file():
        return
    if not dst.exists() or src.stat().st_mtime > dst.stat().st_mtime:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def prune_empty_dirs(root: Path) -> None:
    if not root.is_dir():
        return
    for dirpath, dirs, files in os.walk(root, topdown=False):
        p = Path(dirpath)
        if p == root or any(part.startswith(".") for part in p.relative_to(root).parts):
            continue
        try:
            if not any(p.iterdir()):
                p.rmdir()
        except OSError:
            pass


def enabled_sections(user: dict) -> list[str]:
    secs = []
    if user.get("youtube", True):
        secs.append("youtube")
    for s in ("buecher", "podcasts", "hoerbuecher"):
        if user.get(s, False):
            secs.append(s)
    return secs


def sync_user_files(slug: str, user: dict, seed_only: bool = False) -> dict:
    delivered = load_delivered(slug)
    added = 0
    seeded = 0
    secs = enabled_sections(user)

    for section in secs:
        dst_root = ensure_section_dir(slug, section)
        if section == "buecher":
            refresh_books_meta(slug)

        wanted_cats = user.get("youtube_categories", []) if section == "youtube" else ["*"]

        for src, rel in iter_source_files(section, min_age_sec=0.0 if seed_only else 15.0):
            if section == "youtube" and not category_matches(rel, wanted_cats):
                continue
            key = canonical_key(section, rel)
            dst = dst_root / rel

            if key in delivered:
                # Falls das Video noch beim Nutzer liegt, fehlendes Thumbnail ggf. nachziehen
                if section in ("youtube", "podcasts", "hoerbuecher") and dst.exists():
                    link_companion_thumb(src, dst)
                continue

            if seed_only:
                delivered.add(key)
                seeded += 1
                continue

            if hardlink_or_copy(src, dst):
                added += 1
            if section in ("youtube", "podcasts", "hoerbuecher"):
                link_companion_thumb(src, dst)
            delivered.add(key)

        prune_empty_dirs(dst_root)

    save_delivered(slug, delivered)
    return {"added": added, "seeded": seeded}


# --- Syncthing REST API ---

def st_api_key() -> str | None:
    if not ST_CONFIG_XML.is_file():
        return None
    m = re.search(r"<apikey>([^<]+)</apikey>", ST_CONFIG_XML.read_text(encoding="utf-8"))
    return m.group(1) if m else None


def st_request(method: str, path: str, payload: dict | None = None, timeout: int = 8):
    key = st_api_key()
    if not key:
        raise RuntimeError(f"Syncthing API-Key nicht gefunden ({ST_CONFIG_XML})")
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"X-API-Key": key}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{ST_API}/rest/{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read()
        return json.loads(body) if body else None


def normalize_device_id(raw: str) -> str:
    cleaned = re.sub(r"\s+", "", raw or "").upper()
    if not cleaned:
        return ""
    if not re.fullmatch(r"[A-Z0-9-]{50,70}", cleaned):
        raise ValueError(f"Geräte-ID sieht ungültig aus: {raw!r}")
    return cleaned


def configure_syncthing_user(slug: str, user: dict) -> list[str]:
    dev_id = user.get("device_id", "").strip()
    if not dev_id:
        return []

    my_id = st_request("GET", "system/status")["myID"]
    display = user.get("name", slug)

    # 1. Gerät anlegen/aktualisieren
    existing_devices = {d["deviceID"]: d for d in st_request("GET", "config/devices")}
    if dev_id in existing_devices:
        dev_cfg = existing_devices[dev_id]
        dev_cfg["name"] = display
    else:
        dev_cfg = st_request("GET", "config/defaults/device")
        dev_cfg["deviceID"] = dev_id
        dev_cfg["name"] = display
        dev_cfg["addresses"] = ["dynamic"]
    st_request("PUT", f"config/devices/{dev_id}", dev_cfg)

    # 2. Ordner je aktivem Bereich anlegen/aktualisieren
    existing_folders = {f["id"]: f for f in st_request("GET", "config/folders")}
    folder_default = st_request("GET", "config/defaults/folder")
    configured = []

    for section in enabled_sections(user):
        sec = SECTIONS[section]
        ensure_section_dir(slug, section)
        fid = f"{slug}-{section}"
        container_path = f"{ST_CONTAINER_MEDIEN}/Nutzer/{slug}/{sec['dir']}"

        if fid in existing_folders:
            fcfg = existing_folders[fid]
        else:
            fcfg = json.loads(json.dumps(folder_default))
            fcfg["id"] = fid

        fcfg["label"] = f"{sec['label']} ({display})"
        fcfg["path"] = container_path
        fcfg["type"] = "sendreceive"
        fcfg["ignorePerms"] = True
        fcfg["fsWatcherEnabled"] = True
        fcfg["versioning"] = {"type": "", "params": {}, "cleanupIntervalS": 3600}

        cur_devs = {d["deviceID"]: d for d in fcfg.get("devices", [])}
        for did in (my_id, dev_id):
            if did not in cur_devs:
                cur_devs[did] = {"deviceID": did, "introducedBy": "", "encryptionPassword": ""}
        fcfg["devices"] = list(cur_devs.values())

        st_request("PUT", f"config/folders/{fid}", fcfg)
        configured.append(fid)

    return configured


def remove_syncthing_user(slug: str) -> list[str]:
    removed = []
    try:
        folders = st_request("GET", "config/folders")
    except Exception:
        return removed
    prefix = f"{slug}-"
    for f in folders:
        if f["id"].startswith(prefix) and f["path"].startswith(f"{ST_CONTAINER_MEDIEN}/Nutzer/{slug}/"):
            st_request("DELETE", f"config/folders/{f['id']}")
            removed.append(f["id"])
    return removed


# --- CLI Commands ---

def parse_categories(raw: str | None, all_flag: bool) -> list[str]:
    if all_flag:
        return ["*"]
    if not raw:
        return []
    return [c.strip() for c in raw.split(",") if c.strip()]


def cmd_add(args) -> int:
    cfg = load_config()
    slug = slugify(args.name)
    if slug in cfg["users"]:
        print(f"Nutzer '{slug}' existiert bereits. Nutze 'set' zum Ändern.", file=sys.stderr)
        return 1

    dev_id = normalize_device_id(args.device_id) if args.device_id else ""
    cats = parse_categories(args.categories, args.all)
    user = {
        "name": args.name.strip(),
        "device_id": dev_id,
        "youtube": True,
        "youtube_categories": cats,
        "buecher": bool(args.buecher),
        "podcasts": bool(args.podcasts),
        "hoerbuecher": bool(args.hoerbuecher),
    }
    cfg["users"][slug] = user
    save_config(cfg)

    for sec in enabled_sections(user):
        ensure_section_dir(slug, sec)

    res = sync_user_files(slug, user, seed_only=bool(args.empty))
    st_folders = configure_syncthing_user(slug, user) if dev_id else []

    print(f"Nutzer '{user['name']}' ({slug}) angelegt.")
    if args.empty:
        print(f"  Leer gestartet: {res['seeded']} bestehende Dateien als übersprungen markiert.")
    else:
        print(f"  Verlinkt: {res['added']} Dateien (0 Bytes extra Speicher).")
    if st_folders:
        print(f"  Syncthing freigegeben: {', '.join(st_folders)}")
    else:
        print("  Syncthing: wartet auf --device-id.")
    return 0


def cmd_set(args) -> int:
    cfg = load_config()
    slug = slugify(args.name)
    if slug not in cfg["users"]:
        print(f"Nutzer '{slug}' nicht gefunden.", file=sys.stderr)
        return 1
    user = cfg["users"][slug]

    if args.device_id is not None:
        user["device_id"] = normalize_device_id(args.device_id)
    if args.all:
        user["youtube_categories"] = ["*"]
    elif args.no_categories:
        user["youtube_categories"] = []
    elif args.categories is not None:
        user["youtube_categories"] = parse_categories(args.categories, False)

    if args.buecher is not None:
        user["buecher"] = args.buecher
    if args.podcasts is not None:
        user["podcasts"] = args.podcasts
    if args.hoerbuecher is not None:
        user["hoerbuecher"] = args.hoerbuecher

    save_config(cfg)

    res = sync_user_files(slug, user, seed_only=bool(args.seed_existing))
    st_folders = configure_syncthing_user(slug, user) if user.get("device_id") else []

    print(f"Nutzer '{user['name']}' ({slug}) aktualisiert.")
    if args.seed_existing:
        print(f"  Seed: {res['seeded']} bestehende Dateien übersprungen (ab jetzt nur neue).")
    else:
        print(f"  Neu verlinkt: {res['added']} Dateien.")
    if st_folders:
        print(f"  Syncthing aktiv: {', '.join(st_folders)}")
    return 0


def cmd_send(args) -> int:
    cfg = load_config()
    slug = slugify(args.name)
    if slug not in cfg["users"]:
        print(f"Nutzer '{slug}' nicht gefunden.", file=sys.stderr)
        return 1

    query = args.query
    q_path = Path(query).expanduser()
    matches: list[tuple[Path, Path]] = []
    yt_root = MEDIEN_DIR / "YouTube"

    if q_path.is_file():
        try:
            rel = q_path.resolve().relative_to(yt_root.resolve())
        except ValueError:
            rel = Path("Empfehlungen") / q_path.name
        matches.append((q_path.resolve(), rel))
    else:
        ql = query.lower()
        for src, rel in iter_source_files("youtube", min_age_sec=0.0):
            if ql in rel.as_posix().lower():
                matches.append((src, rel))

    if not matches:
        print(f"Nichts gefunden für: {query!r}", file=sys.stderr)
        return 1

    dst_root = ensure_section_dir(slug, "youtube")
    delivered = load_delivered(slug)
    sent = 0
    for src, rel in matches:
        key = canonical_key("youtube", rel)
        if key in delivered and not args.force:
            print(f"  Bereits ausgeliefert (nutze --force zum nochmal senden): {rel}")
            continue
        dst = dst_root / rel
        if hardlink_or_copy(src, dst):
            link_companion_thumb(src, dst)
            delivered.add(key)
            sent += 1
            print(f"  Gesendet an {slug}: {rel}")
    save_delivered(slug, delivered)
    print(f"Fertig: {sent} Datei(en) verlinkt.")
    return 0


def cmd_sync(args) -> int:
    cfg = load_config()
    targets = [slugify(args.name)] if args.name else list(cfg["users"].keys())
    for slug in targets:
        if slug not in cfg["users"]:
            print(f"Nutzer '{slug}' nicht gefunden.", file=sys.stderr)
            return 1
        user = cfg["users"][slug]
        res = sync_user_files(slug, user, seed_only=False)
        if user.get("device_id"):
            try:
                configure_syncthing_user(slug, user)
            except Exception as exc:
                print(f"[{slug}] Syncthing-Warnung: {exc}", file=sys.stderr)
        if res["added"] > 0 or args.verbose:
            print(f"[{slug}] +{res['added']} neue Datei(en)")
    return 0


def cmd_status(args) -> int:
    cfg = load_config()
    if not cfg["users"]:
        print("Keine Nutzer angelegt.")
        return 0

    conns = {}
    try:
        conns = st_request("GET", "system/connections").get("connections", {})
    except Exception:
        pass

    for slug, user in cfg["users"].items():
        dev_id = user.get("device_id", "")
        cats = user.get("youtube_categories", [])
        cat_str = "ALLE" if "*" in cats else (", ".join(cats) if cats else "(keine Auto-Kategorien)")
        extras = [s for s in ("buecher", "podcasts", "hoerbuecher") if user.get(s)]
        yt_dir = NUTZER_ROOT / slug / "YouTube"
        n_vids = sum(1 for _ in iter_target_media(yt_dir, VIDEO_EXTS)) if yt_dir.is_dir() else 0

        if not dev_id:
            st_state = "wartet auf Geräte-ID"
        elif dev_id in conns and conns[dev_id].get("connected"):
            st_state = f"verbunden ({conns[dev_id].get('address', '?')})"
        else:
            st_state = f"offline ({dev_id[:7]}…)"

        print(f"• {user['name']} ({slug}) — {st_state}")
        print(f"  YouTube: {cat_str} ({n_vids} Dateien im Ordner) | Extras: {', '.join(extras) if extras else 'keine'}")
    return 0


def iter_target_media(root: Path, exts: set[str]):
    for r, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            if not f.startswith(".") and Path(f).suffix.lower() in exts:
                yield Path(r) / f


def cmd_remove(args) -> int:
    cfg = load_config()
    slug = slugify(args.name)
    if slug not in cfg["users"]:
        print(f"Nutzer '{slug}' nicht gefunden.", file=sys.stderr)
        return 1
    del cfg["users"][slug]
    save_config(cfg)
    removed_st = remove_syncthing_user(slug)
    if args.delete_files:
        u_dir = NUTZER_ROOT / slug
        if u_dir.exists():
            shutil.rmtree(u_dir)
    print(f"Nutzer '{slug}' entfernt. Syncthing-Ordner entfernt: {', '.join(removed_st) if removed_st else 'keine'}.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="Mehrnutzer-Sync für OfflineMedia (Hardlinks + Syncthing)")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_add = sub.add_parser("add", help="Neuen Nutzer anlegen")
    p_add.add_argument("name", help="Anzeigename (z. B. Phillip)")
    p_add.add_argument("--device-id", default="", help="Syncthing Geräte-ID")
    p_add.add_argument("--categories", default="", help="Kommagetrennte YouTube-Kategorien, z. B. 'Dokus,Serien'")
    p_add.add_argument("--all", action="store_true", help="Alle YouTube-Kategorien")
    p_add.add_argument("--buecher", action="store_true", help="Bücher mit freigeben")
    p_add.add_argument("--podcasts", action="store_true", help="Podcasts mit freigeben")
    p_add.add_argument("--hoerbuecher", action="store_true", help="Hörbücher mit freigeben")
    p_add.add_argument("--empty", action="store_true", help="Leer starten (nur künftige neue Videos)")
    p_add.set_defaults(func=cmd_add)

    p_set = sub.add_parser("set", help="Nutzer-Einstellungen ändern")
    p_set.add_argument("name")
    p_set.add_argument("--device-id", default=None)
    p_set.add_argument("--categories", default=None)
    p_set.add_argument("--all", action="store_true")
    p_set.add_argument("--no-categories", action="store_true")
    p_set.add_argument("--buecher", action=argparse.BooleanOptionalAction, default=None)
    p_set.add_argument("--podcasts", action=argparse.BooleanOptionalAction, default=None)
    p_set.add_argument("--hoerbuecher", action=argparse.BooleanOptionalAction, default=None)
    p_set.add_argument("--seed-existing", action="store_true", help="Bestehende Dateien überspringen, nur ab jetzt neue liefern")
    p_set.set_defaults(func=cmd_set)

    p_send = sub.add_parser("send", help="Einzelnes Video / Suche direkt an Nutzer schicken")
    p_send.add_argument("name")
    p_send.add_argument("query", help="Suchbegriff im Dateinamen/Pfad oder voller Dateipfad")
    p_send.add_argument("--force", action="store_true", help="Auch senden, wenn schon mal ausgeliefert")
    p_send.set_defaults(func=cmd_send)

    p_sync = sub.add_parser("sync", help="Alle (oder einen) Nutzer synchronisieren")
    p_sync.add_argument("name", nargs="?")
    p_sync.add_argument("-v", "--verbose", action="store_true")
    p_sync.set_defaults(func=cmd_sync)

    p_st = sub.add_parser("status", help="Status aller Nutzer anzeigen")
    p_st.set_defaults(func=cmd_status)

    p_rm = sub.add_parser("remove", help="Nutzer entfernen")
    p_rm.add_argument("name")
    p_rm.add_argument("--delete-files", action="store_true", help="Hardlink-Ordner des Nutzers ebenfalls löschen")
    p_rm.set_defaults(func=cmd_remove)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
