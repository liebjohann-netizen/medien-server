import asyncio
import hashlib
import json
import mimetypes
import os
import re
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import feedparser
import httpx

from . import db
from .discovery import USER_AGENT, _extract_audio_enclosure, parse_duration_secs, show_code_from_url

PODCASTS_DIR = Path(os.environ.get("PODCASTS_DIR", "/podcasts"))
AUDIOBOOKS_DIR = Path(os.environ.get("AUDIOBOOKS_DIR", "/audiobooks"))

AUDIO_EXTS = {".mp3", ".m4a", ".m4b", ".opus", ".ogg", ".flac", ".wav", ".aac"}
MIME_TO_EXT = {
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/m4a": ".m4a",
    "audio/x-m4b": ".m4b",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/flac": ".flac",
    "audio/wav": ".wav",
    "audio/aac": ".aac",
}

_worker_lock = asyncio.Lock()
_download_sem = asyncio.Semaphore(3)
_active_downloads: Dict[Tuple[str, str], Dict[str, Any]] = {}
_bg_tasks: Set[asyncio.Task] = set()


def safe_name(raw: str, max_len: int = 90, fallback: str = "Audio") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "", raw or "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip(". ")
    return (cleaned[:max_len] or fallback).strip(". ") or fallback


def episode_code(ep_key: str) -> str:
    digest = hashlib.sha1((ep_key or "").encode("utf-8", "ignore")).hexdigest()[:8]
    return f"ep-{digest}"


def record_audio_archive(
    base_root: Path, code: str, feed_url: str, title: str, author: str = ""
) -> None:
    """Persistently records a show or episode code in .downloaded-ids.txt."""
    if not code or not base_root.exists():
        return
    arch = base_root / ".downloaded-ids.txt"
    existing: Set[str] = set()
    try:
        if arch.exists():
            for line in arch.read_text(encoding="utf-8", errors="ignore").splitlines():
                cid = line.split("\t", 1)[0].strip().lower()
                if cid:
                    existing.add(cid)
        if code.lower() not in existing:
            c_url = (feed_url or "").replace("\t", " ").replace("\n", " ").strip()
            c_title = (title or "").replace("\t", " ").replace("\n", " ").strip()
            c_author = (author or "").replace("\t", " ").replace("\n", " ").strip()
            with arch.open("a", encoding="utf-8") as fh:
                fh.write(f"{code}\t{c_url}\t{c_title}\t{c_author}\n")
    except OSError:
        pass


def load_archived_episode_codes(base_root: Path) -> Set[str]:
    codes: Set[str] = set()
    arch = base_root / ".downloaded-ids.txt"
    if not arch.exists():
        return codes
    try:
        for line in arch.read_text(encoding="utf-8", errors="ignore").splitlines():
            cid = line.split("\t", 1)[0].strip().lower()
            if cid.startswith("ep-"):
                codes.add(cid)
    except OSError:
        pass
    return codes


def write_show_meta(show_dir: Path, feed_url: str, title: str, author: str = "") -> str:
    code = show_code_from_url(feed_url)
    try:
        show_dir.mkdir(parents=True, exist_ok=True)
        meta_path = show_dir / ".show-meta.json"
        meta_path.write_text(
            json.dumps(
                {"code": code, "feed_url": feed_url, "title": title, "author": author},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass
    return code


def episode_key(entry: Any, audio_url: str) -> str:
    guid = entry.get("id") or entry.get("guid")
    if isinstance(guid, str) and guid.strip():
        return guid.strip()
    if audio_url:
        return audio_url.strip()
    return str(entry.get("title") or "").strip()


def _infer_audio_ext(audio_url: str, audio_type: str = "") -> str:
    path = urllib.parse.urlparse(audio_url or "").path
    ext = Path(path).suffix.lower()
    if ext in AUDIO_EXTS:
        return ext
    mime = (audio_type or "").split(";")[0].strip().lower()
    if mime in MIME_TO_EXT:
        return MIME_TO_EXT[mime]
    guessed = mimetypes.guess_extension(mime) if mime else None
    if guessed and guessed.lower() in AUDIO_EXTS:
        return guessed.lower()
    return ".mp3"


async def fetch_rss_feed(feed_url: str) -> Dict[str, Any]:
    async with httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=25.0
    ) as client:
        r = await client.get(feed_url)
        r.raise_for_status()
        raw = r.text

    parsed = await asyncio.to_thread(feedparser.parse, raw)
    feed = parsed.get("feed") or {}

    image = ""
    if isinstance(feed.get("image"), dict):
        image = feed["image"].get("href") or feed["image"].get("url") or ""
    if not image and isinstance(feed.get("itunes_image"), dict):
        image = feed["itunes_image"].get("href") or ""

    episodes: List[Dict[str, Any]] = []
    for idx, entry in enumerate(parsed.get("entries") or []):
        audio_url, audio_type = _extract_audio_enclosure(entry)
        if not audio_url:
            continue
        title = (entry.get("title") or f"Folge {idx + 1}").strip()
        duration_secs = parse_duration_secs(entry.get("itunes_duration") or "")
        ep_type = str(entry.get("itunes_episodetype") or "full").lower()
        title_low = title.lower()
        is_trailer = (
            ep_type == "trailer"
            or any(kw in title_low for kw in ("trailer", "teaser", "vorschau", "promo"))
        )
        ts = 0.0
        pp = entry.get("published_parsed") or entry.get("updated_parsed")
        if pp:
            try:
                ts = time.mktime(pp)
            except Exception:
                ts = 0.0
        episodes.append(
            {
                "idx": idx,
                "key": episode_key(entry, audio_url),
                "title": title,
                "audio_url": audio_url,
                "audio_type": audio_type,
                "published_ts": ts,
                "duration_secs": duration_secs,
                "is_trailer": is_trailer,
            }
        )

    return {
        "title": (feed.get("title") or "").strip(),
        "author": (feed.get("author") or feed.get("itunes_author") or "").strip(),
        "artwork": image,
        "language": (feed.get("language") or "de")[:2].lower(),
        "episodes": episodes,
    }


def sort_rss_episodes(episodes: List[Dict[str, Any]], mode: str) -> List[Dict[str, Any]]:
    valid = [e for e in (episodes or []) if e.get("audio_url")]
    if mode == "latest":
        valid.sort(key=lambda e: (-float(e.get("published_ts") or 0.0), int(e.get("idx") or 0)))
        return valid

    # Series: oldest first (Episode 1 -> Episode 2 -> ...), trailers last
    valid.sort(
        key=lambda e: (
            float(e["published_ts"]) if float(e.get("published_ts") or 0.0) > 0 else float("inf"),
            -int(e.get("idx") or 0),
        )
    )
    full_eps = [e for e in valid if not e.get("is_trailer")]
    trailers = [e for e in valid if e.get("is_trailer")]
    return (full_eps + trailers) if full_eps else valid


def resolve_show_dir(
    title: str, category: str = "podcast", existing_folder_rel: str = ""
) -> Tuple[Path, Path, str]:
    rel = (existing_folder_rel or "").strip().strip("/")
    if rel and "/" in rel:
        bucket, name = rel.split("/", 1)
        base_root = AUDIOBOOKS_DIR if bucket == "audiobooks" else PODCASTS_DIR
        clean_name = safe_name(name, max_len=90, fallback="Show")
        return base_root, base_root / clean_name, f"{bucket}/{clean_name}"

    bucket = "audiobooks" if category == "hoerbuch" else "podcasts"
    base_root = AUDIOBOOKS_DIR if bucket == "audiobooks" else PODCASTS_DIR
    clean_name = safe_name(title, max_len=90, fallback="Show")
    return base_root, base_root / clean_name, f"{bucket}/{clean_name}"


def list_local_audio_files(show_dir: Path) -> List[Dict[str, Any]]:
    if not show_dir.exists() or not show_dir.is_dir():
        return []
    files = []
    for entry in sorted(show_dir.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file():
            continue
        name = entry.name
        if name.startswith(".") or ".syncthing." in name or name.endswith(".part"):
            continue
        if entry.suffix.lower() not in AUDIO_EXTS:
            continue
        try:
            st = entry.stat()
            files.append(
                {
                    "file_name": name,
                    "title": entry.stem,
                    "size_bytes": st.st_size,
                    "mtime": st.st_mtime,
                }
            )
        except OSError:
            pass
    return files


def count_all_local_audio() -> Dict[str, int]:
    def _count(root: Path) -> int:
        if not root.exists():
            return 0
        total = 0
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fn in filenames:
                if fn.startswith(".") or ".syncthing." in fn or fn.endswith(".part"):
                    continue
                if Path(fn).suffix.lower() in AUDIO_EXTS:
                    total += 1
        return total

    p_cnt = _count(PODCASTS_DIR)
    a_cnt = _count(AUDIOBOOKS_DIR)
    return {
        "podcasts_count": p_cnt,
        "audiobooks_count": a_cnt,
        "local_episodes_count": p_cnt + a_cnt,
    }


def get_active_downloads_for_feed(feed_url: str) -> List[Dict[str, Any]]:
    return [
        dict(info)
        for (f_url, _), info in _active_downloads.items()
        if f_url == feed_url
    ]


def get_active_downloads() -> List[Dict[str, Any]]:
    return [dict(info) for info in _active_downloads.values()]


def get_active_downloads_count() -> int:
    return len(_active_downloads)


async def _ensure_cover(base_root: Path, show_dir: Path, artwork_url: str) -> None:
    if not artwork_url or not artwork_url.startswith("http"):
        return
    cover_path = show_dir / "cover.jpg"
    if cover_path.exists() and cover_path.stat().st_size > 1024:
        return
    tmp_dir = base_root / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_file = tmp_dir / f"cover-{uuid.uuid4().hex[:10]}.part"
    try:
        async with httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=20.0
        ) as client:
            r = await client.get(artwork_url)
            r.raise_for_status()
            if len(r.content) > 512:
                show_dir.mkdir(parents=True, exist_ok=True)
                tmp_file.write_bytes(r.content)
                os.replace(tmp_file, cover_path)
    except Exception:
        pass
    finally:
        tmp_file.unlink(missing_ok=True)


async def _download_episode_bg(
    feed_url: str,
    feed_title: str,
    base_root: Path,
    show_dir: Path,
    ep: Dict[str, Any],
    order_num: Optional[int],
    artwork_url: str,
    action_label: str,
) -> None:
    ep_key = ep["key"]
    ep_code = episode_code(ep_key)
    ep_title = ep.get("title") or "Folge"
    audio_url = ep.get("audio_url") or ""
    ext = _infer_audio_ext(audio_url, ep.get("audio_type") or "")
    clean_ep = safe_name(ep_title, max_len=82, fallback="Folge")
    file_name = (
        f"{order_num:03d} - {clean_ep} [{ep_code}]{ext}"
        if order_num is not None
        else f"{clean_ep} [{ep_code}]{ext}"
    )

    tmp_dir = base_root / ".tmp"
    tmp_file = tmp_dir / f"ep-{uuid.uuid4().hex[:12]}.part"

    try:
        async with _download_sem:
            show_dir.mkdir(parents=True, exist_ok=True)
            tmp_dir.mkdir(parents=True, exist_ok=True)

            await _ensure_cover(base_root, show_dir, artwork_url)

            target_path = show_dir / file_name
            if target_path.exists() and target_path.stat().st_size > 4096:
                size = target_path.stat().st_size
                db.mark_episode_history(
                    feed_url,
                    ep_key,
                    title=ep_title,
                    status="downloaded",
                    file_name=file_name,
                    size_bytes=size,
                )
                return

            total_bytes = 0
            timeout = httpx.Timeout(connect=20.0, read=180.0, write=30.0, pool=30.0)
            async with httpx.AsyncClient(
                headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=timeout
            ) as client:
                async with client.stream("GET", audio_url) as resp:
                    resp.raise_for_status()
                    prog = _active_downloads.get((feed_url, ep_key), {})
                    prog["total"] = int(resp.headers.get("content-length") or 0)
                    with open(tmp_file, "wb") as out:
                        async for chunk in resp.aiter_bytes(chunk_size=131072):
                            if chunk:
                                out.write(chunk)
                                total_bytes += len(chunk)
                                prog["done"] = total_bytes

            if total_bytes < 1024:
                raise RuntimeError("Heruntergeladene Audiodatei ist leer oder zu klein.")

            os.replace(tmp_file, target_path)
            record_audio_archive(base_root, ep_code, feed_url, ep_title, feed_title)
            db.mark_episode_history(
                feed_url,
                ep_key,
                title=ep_title,
                status="downloaded",
                file_name=file_name,
                size_bytes=total_bytes,
            )
            mb = total_bytes / (1024 * 1024)
            db.log_activity(
                action=action_label,
                feed_title=feed_title,
                episode_title=ep_title,
                message=f"Geladen ({mb:.1f} MB) → {show_dir.name}/{file_name}",
            )
    except Exception as exc:
        tmp_file.unlink(missing_ok=True)
        db.delete_episode_history_entry(feed_url, ep_key)
        db.log_activity(
            action="download_error",
            level="error",
            feed_title=feed_title,
            episode_title=ep_title,
            message=f"Download fehlgeschlagen ({ep_title}): {exc}",
        )
    finally:
        _active_downloads.pop((feed_url, ep_key), None)


def _schedule_downloads(
    feed_url: str,
    feed_title: str,
    base_root: Path,
    show_dir: Path,
    picks: List[Tuple[Dict[str, Any], Optional[int]]],
    artwork_url: str,
    action_label: str,
) -> List[str]:
    started_titles: List[str] = []
    for ep, order_num in picks:
        ep_key = ep["key"]
        if (feed_url, ep_key) in _active_downloads:
            continue
        ep_title = ep.get("title") or "Folge"
        _active_downloads[(feed_url, ep_key)] = {
            "key": ep_key,
            "title": ep_title,
            "feed_title": feed_title,
            "started_at": time.time(),
            "done": 0,
            "total": 0,
        }
        db.mark_episode_history(
            feed_url,
            ep_key,
            title=ep_title,
            status="downloading",
        )
        task = asyncio.create_task(
            _download_episode_bg(
                feed_url=feed_url,
                feed_title=feed_title,
                base_root=base_root,
                show_dir=show_dir,
                ep=ep,
                order_num=order_num,
                artwork_url=artwork_url,
                action_label=action_label,
            )
        )
        _bg_tasks.add(task)
        task.add_done_callback(_bg_tasks.discard)
        started_titles.append(ep_title)
    return started_titles


async def subscribe_and_download(
    feed_url: str,
    title: str = "",
    author: str = "",
    artwork: str = "",
    language: str = "de",
    category: str = "hoerspiel",
    mode: str = "series",
    auto_next: int = 1,
    keep_ahead: int = 2,
) -> Dict[str, Any]:
    feed_data = await fetch_rss_feed(feed_url)
    resolved_title = title or feed_data.get("title") or "Podcast"
    resolved_author = author or feed_data.get("author") or ""
    resolved_art = artwork or feed_data.get("artwork") or ""
    resolved_lang = language or feed_data.get("language") or "de"
    rss_episodes = feed_data.get("episodes") or []

    existing = db.get_tracked_feed_by_url(feed_url)
    base_root, show_dir, folder_rel = resolve_show_dir(
        resolved_title,
        category=category or "podcast",
        existing_folder_rel=(existing or {}).get("folder_rel", ""),
    )
    show_code = write_show_meta(show_dir, feed_url, resolved_title, resolved_author)
    record_audio_archive(base_root, show_code, feed_url, resolved_title, resolved_author)

    tracked = db.upsert_tracked_feed(
        feed_url=feed_url,
        title=resolved_title,
        folder_rel=folder_rel,
        author=resolved_author,
        artwork=resolved_art,
        language=resolved_lang,
        category=category or "podcast",
        mode=mode,
        auto_next=auto_next,
        keep_ahead=max(1, keep_ahead),
    )

    ordered = sort_rss_episodes(rss_episodes, mode)
    history = db.get_episode_history(feed_url)
    archived_eps = load_archived_episode_codes(base_root)
    skip_keys = set(history.keys()) | {
        k for (u, k) in _active_downloads.keys() if u == feed_url
    }

    picks: List[Tuple[Dict[str, Any], Optional[int]]] = []
    for pos, ep in enumerate(ordered, start=1):
        k = ep.get("key")
        if not k or k in skip_keys or episode_code(k) in archived_eps:
            continue
        picks.append((ep, pos if mode == "series" else None))
        if len(picks) >= max(1, keep_ahead):
            break

    started = _schedule_downloads(
        feed_url=feed_url,
        feed_title=resolved_title,
        base_root=base_root,
        show_dir=show_dir,
        picks=picks,
        artwork_url=resolved_art,
        action_label="download",
    )

    if started:
        db.log_activity(
            action="subscribe",
            feed_title=resolved_title,
            episode_title=started[0],
            message=f"Gestartet ({'Serie Teil für Teil' if mode == 'series' else 'Neueste Folge'}): {', '.join(started)}",
        )
    else:
        db.log_activity(
            action="subscribe",
            feed_title=resolved_title,
            message="Serie gespeichert (keine neue Folge zum Laden gefunden).",
        )

    return {
        "tracked": tracked,
        "folder_rel": folder_rel,
        "downloaded_episodes": started,
        "total_feed_episodes": len(ordered),
    }


async def pull_next_for_feed(feed_id: int) -> Dict[str, Any]:
    feed = db.get_tracked_feed(feed_id)
    if not feed:
        raise ValueError("Feed nicht gefunden.")

    base_root, show_dir, folder_rel = resolve_show_dir(
        feed["title"], feed.get("category", "podcast"), feed.get("folder_rel", "")
    )
    if folder_rel != feed.get("folder_rel"):
        db.update_tracked_feed(feed["id"], {"folder_rel": folder_rel})

    feed_data = await fetch_rss_feed(feed["feed_url"])
    mode = feed.get("mode", "series")
    ordered = sort_rss_episodes(feed_data.get("episodes") or [], mode)
    history = db.get_episode_history(feed["feed_url"])
    archived_eps = load_archived_episode_codes(base_root)
    skip_keys = set(history.keys()) | {
        k for (u, k) in _active_downloads.keys() if u == feed["feed_url"]
    }

    next_pick: Optional[Tuple[Dict[str, Any], Optional[int]]] = None
    for pos, ep in enumerate(ordered, start=1):
        k = ep.get("key")
        if k and k not in skip_keys and episode_code(k) not in archived_eps:
            next_pick = (ep, pos if mode == "series" else None)
            break

    if not next_pick:
        return {"downloaded": None, "message": "Keine weitere ungehörte Folge im Feed verfügbar."}

    started = _schedule_downloads(
        feed_url=feed["feed_url"],
        feed_title=feed["title"],
        base_root=base_root,
        show_dir=show_dir,
        picks=[next_pick],
        artwork_url=feed.get("artwork") or feed_data.get("artwork") or "",
        action_label="manual_next",
    )
    ep_title = started[0] if started else next_pick[0].get("title") or "Folge"
    return {"downloaded": ep_title, "message": f"Download gestartet: {ep_title}"}


def delete_local_episode(feed_id: int, file_name: str) -> Dict[str, Any]:
    feed = db.get_tracked_feed(feed_id)
    if not feed:
        raise ValueError("Feed nicht gefunden.")
    clean = Path(file_name).name
    if not clean or clean != file_name or clean.startswith("."):
        raise ValueError("Ungültiger Dateiname.")

    _, show_dir, _ = resolve_show_dir(
        feed["title"], feed.get("category", "podcast"), feed.get("folder_rel", "")
    )
    target = show_dir / clean
    if not target.exists() or not target.is_file():
        raise FileNotFoundError("Audiodatei nicht gefunden.")

    target.unlink()
    now = time.time()
    history = db.get_episode_history(feed["feed_url"])
    for key, h in history.items():
        if h.get("file_name") == clean and h.get("status") != "deleted":
            db.mark_episode_history(
                feed["feed_url"],
                key,
                title=h.get("title") or clean,
                status="deleted",
                file_name=clean,
                deleted_at=now,
            )
    db.log_activity(
        action="manual_delete",
        feed_title=feed["title"],
        episode_title=clean,
        message=f"Lokal gelöscht: {clean}",
    )
    return {"ok": True, "deleted": clean}


async def run_worker_cycle(manual: bool = False) -> Dict[str, Any]:
    async with _worker_lock:
        feeds = db.list_tracked_feeds()
        now = time.time()
        deleted_detected = 0
        downloaded_count = 0
        checked_feeds = 0

        for feed in feeds:
            checked_feeds += 1
            base_root, show_dir, folder_rel = resolve_show_dir(
                feed["title"], feed.get("category", "podcast"), feed.get("folder_rel", "")
            )
            if folder_rel != feed.get("folder_rel"):
                db.update_tracked_feed(feed["id"], {"folder_rel": folder_rel})

            if not (show_dir / ".show-meta.json").exists() and show_dir.exists():
                sc = write_show_meta(show_dir, feed["feed_url"], feed["title"], feed.get("author") or "")
                record_audio_archive(base_root, sc, feed["feed_url"], feed["title"], feed.get("author") or "")

            local_files = list_local_audio_files(show_dir)
            local_names = {f["file_name"] for f in local_files}
            history = db.get_episode_history(feed["feed_url"])

            # Detect episodes deleted on the phone (OfflineMedia -> Syncthing)
            for key, h in history.items():
                if h.get("status") == "downloaded":
                    fn = (h.get("file_name") or "").strip()
                    if fn and fn not in local_names:
                        db.mark_episode_history(
                            feed["feed_url"],
                            key,
                            title=h.get("title") or fn,
                            status="deleted",
                            file_name=fn,
                            deleted_at=now,
                        )
                        deleted_detected += 1
                        db.log_activity(
                            action="heard_deleted",
                            feed_title=feed["title"],
                            episode_title=h.get("title") or fn,
                            message=f"Als gehört/gelöscht erkannt (nicht mehr im Ordner): {h.get('title') or fn}",
                        )
                elif h.get("status") == "downloading" and (feed["feed_url"], key) not in _active_downloads:
                    # Stale downloading entry after a container restart -> allow retry
                    db.delete_episode_history_entry(feed["feed_url"], key)

            # Auto-Next check
            keep_ahead = max(1, int(feed.get("keep_ahead") or 1))
            in_flight = len(get_active_downloads_for_feed(feed["feed_url"]))
            if int(feed.get("auto_next") or 0) == 1 and feed.get("mode") != "manual":
                needed = keep_ahead - (len(local_files) + in_flight)
                if needed > 0:
                    try:
                        feed_data = await fetch_rss_feed(feed["feed_url"])
                        mode = feed.get("mode", "series")
                        ordered = sort_rss_episodes(feed_data.get("episodes") or [], mode)
                        refreshed_history = db.get_episode_history(feed["feed_url"])
                        archived_eps = load_archived_episode_codes(base_root)
                        skip_keys = set(refreshed_history.keys()) | {
                            k for (u, k) in _active_downloads.keys() if u == feed["feed_url"]
                        }

                        picks: List[Tuple[Dict[str, Any], Optional[int]]] = []
                        for pos, ep in enumerate(ordered, start=1):
                            k = ep.get("key")
                            if k and k not in skip_keys and episode_code(k) not in archived_eps:
                                picks.append((ep, pos if mode == "series" else None))
                                skip_keys.add(k)
                                if len(picks) >= needed:
                                    break

                        if picks:
                            started = _schedule_downloads(
                                feed_url=feed["feed_url"],
                                feed_title=feed["title"],
                                base_root=base_root,
                                show_dir=show_dir,
                                picks=picks,
                                artwork_url=feed.get("artwork") or feed_data.get("artwork") or "",
                                action_label="auto_next",
                            )
                            downloaded_count += len(started)
                            for ep_title in started:
                                db.log_activity(
                                    action="auto_next",
                                    feed_title=feed["title"],
                                    episode_title=ep_title,
                                    message=f"Auto-Next gestartet: {ep_title}",
                                )
                    except Exception as exc:
                        db.log_activity(
                            action="auto_next_error",
                            level="error",
                            feed_title=feed["title"],
                            message=f"Auto-Next Feed-Prüfung fehlgeschlagen: {exc}",
                        )

        if manual and deleted_detected == 0 and downloaded_count == 0:
            db.log_activity(
                action="worker_check",
                message=f"Prüfung abgeschlossen ({checked_feeds} Show(s) geprüft, alles aktuell).",
            )

        return {
            "ok": True,
            "checked_feeds": checked_feeds,
            "deleted": deleted_detected,
            "downloaded": downloaded_count,
        }
