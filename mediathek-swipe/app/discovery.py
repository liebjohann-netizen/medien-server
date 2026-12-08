import hashlib
import html
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

import httpx

USER_AGENT = "MediathekSwipe/1.0 (+http://localhost:8085)"
MEDIATHEK_API = "https://mediathekviewweb.de/api/query"
VIDEOS_ROOT = Path(os.environ.get("VIDEOS_ROOT", "/videos"))
MEDIATHEK_DIR = VIDEOS_ROOT / "Mediathek"
MEDIATHEK_ARCHIVE_FILE = VIDEOS_ROOT / ".downloaded-mediathek-ids.txt"
MEDIATHEK_CODE_RE = re.compile(r"\[(mt-[a-z0-9]{6,16})\]", re.I)

_QUERY_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_THUMB_CACHE: Dict[str, Tuple[float, str]] = {}
QUERY_TTL = 600
THUMB_TTL = 3600

# Public broadcaster domains allowed for og:image lookup
ALLOWED_HOSTS = (
    "arte.tv",
    "ardmediathek.de",
    "daserste.de",
    "zdf.de",
    "3sat.de",
    "funk.net",
    "phoenix.de",
    "wdr.de",
    "ndr.de",
    "br.de",
    "swr.de",
    "hr-fernsehen.de",
    "mdr.de",
    "rbb-online.de",
    "kika.de",
    "orf.at",
    "srf.ch",
)

CHANNEL_MAP: Dict[str, List[str]] = {
    "all": ["ARTE.DE", "ZDF", "ARD", "3sat", "funk.net", "PHOENIX"],
    "arte": ["ARTE.DE"],
    "zdf": ["ZDF"],
    "ard": ["ARD"],
    "3sat": ["3sat"],
    "funk": ["funk.net"],
    "phoenix": ["PHOENIX"],
}

TOPIC_QUERIES: Dict[str, str] = {
    "all": "",
    "doku": "Doku",
    "wissenschaft": "Wissenschaft",
    "geschichte": "Geschichte",
    "kultur": "Kultur",
    "film": "Spielfilm",
    "serie": "Folge",
    "satire": "Satire",
    "anime": "Anime Animation",
}

DURATION_RANGES: Dict[str, Tuple[int, Optional[int]]] = {
    "all": (600, None),        # >= 10 Min
    "medium": (900, 2700),     # 15–45 Min
    "long": (2700, 5400),      # 45–90 Min
    "movie": (5400, None),     # >= 90 Min
}

SKIP_TITLE_PATTERNS = re.compile(
    r"\b(audiodeskription|gebärdensprache|hörfassung|klare sprache|mit untertitel|originalfassung|omu|dgs|ut\b|ad\b)\b"
    r"|\((ad|dgs|ut|ov|omu)\)",
    re.IGNORECASE,
)

# Skip pure news/weather/sports/kids filler when browsing "all" without a search query
SKIP_TOPIC_PATTERNS = re.compile(
    r"\b(tagesschau|tagesthemen|heute journal|heute xpress|heute 19|wetter|sportstudio|sportschau|sandmännchen|sesamstraße|sturm der liebe|rote rosen|in aller freundschaft|morgenmagazin|mittagsmagazin|presseclub|maybrit illner|markus lanz|maischberger|hart aber fair|carien miosga|caren miosga|zdf-fernsehgarten)\b",
    re.IGNORECASE,
)


def norm_title(text: str) -> str:
    s = (text or "").lower()
    s = re.sub(r"[^a-z0-9äöüß]+", " ", s).strip()
    return s


def safe_name(text: str, max_len: int = 85) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "", text or "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip(". ")
    return (cleaned[:max_len] or "Mediathek").strip()


def classify_video_category(title: str, topic: str = "", description: str = "") -> str:
    t = f" {title} {topic} {description[:200]} ".lower()
    if any(k in t for k in ["anime", "manga", "kurzfilm", "short film", "animation", "trickfilm", "studio ghibli"]):
        return "Anime & Kurzfilme"
    if any(k in t for k in ["gaming", "videospiel", "esport", "nintendo", "playstation", "minecraft", "speedrun"]):
        return "Gaming"
    if any(k in t for k in ["konzert", "concert", "oper", "orchester", "musik", "jazz", "live session", "soundtrack", "symphonie", "popkultur"]):
        return "Musik"
    if any(k in t for k in ["psycholog", "philosoph", "mindset", "achtsam", "selbsthilfe", "gewohnheit", "motivation", "stoiz"]):
        return "Self-Help"
    if any(k in t for k in ["klima", "umwelt", "natur", "tier", "ozean", "wald", "naturschutz", "energie", "artenschutz", "ökosystem", "wildnis"]):
        return "Umwelt"
    if any(k in t for k in ["wissenschaft", "physik", "biologie", "medizin", "gesundheit", "gehirn", "weltall", "kosmos", "universum", "quanten", "forschung", "evolution", "chemie", "terra x", "quarks", "nano"]):
        return "Wissenschaft"
    if any(k in t for k in ["künstliche intelligenz", " ki ", "robot", "software", "computer", "internet", "cyber", "hacker", "digital", "technik", "raumfahrt", "weltraum"]):
        return "Technik & KI"
    if any(k in t for k in ["wirtschaft", "finanz", "geld", "kapital", "inflation", "bank", "konzern", "arbeit", "handel", "börse", "konsum"]):
        return "Wirtschaft"
    if any(k in t for k in ["geschichte", "histor", "krieg", "politik", "demokratie", "diktat", "imperium", "antike", "mittelalter", "revolution", "weltkrieg", "zeitgeschichte", "europa", "gesellschaft"]):
        return "Geschichte & Politik"
    if any(k in t for k in ["spielfilm", "tatort", "krimi", "thriller", "drama", "komödie", "serie"]):
        return "Filme & Serien"
    return "Dokus"


def mediathek_code(item_id: str) -> str:
    raw = (item_id or "").strip()
    if re.match(r"^mt-[a-z0-9]{6,16}$", raw, re.I):
        return raw.lower()
    digest = hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()[:8]
    return f"mt-{digest}"


def record_downloaded_mediathek_id(item_id: str, title: str, channel: str = "") -> str:
    code = mediathek_code(item_id)
    if not VIDEOS_ROOT.exists():
        return code
    existing: Set[str] = set()
    try:
        if MEDIATHEK_ARCHIVE_FILE.exists():
            for line in MEDIATHEK_ARCHIVE_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
                cid = line.split("\t", 1)[0].strip().lower()
                if cid:
                    existing.add(cid)
        if code.lower() not in existing:
            c_id = (item_id or "").replace("\t", " ").replace("\n", " ").strip()
            c_title = (title or "").replace("\t", " ").replace("\n", " ").strip()
            c_ch = (channel or "").replace("\t", " ").replace("\n", " ").strip()
            with MEDIATHEK_ARCHIVE_FILE.open("a", encoding="utf-8") as fh:
                fh.write(f"{code}\t{c_id}\t{c_title}\t{c_ch}\n")
    except OSError:
        pass
    return code


def scan_existing_videos() -> Tuple[Set[str], Set[str], int]:
    owned_codes: Set[str] = set()
    owned_titles: Set[str] = set()
    count = 0
    if not VIDEOS_ROOT.exists():
        return owned_codes, owned_titles, 0
    try:
        for root, dirs, files in os.walk(VIDEOS_ROOT):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for fn in files:
                if fn.startswith(".") or ".syncthing." in fn:
                    continue
                f = Path(root) / fn
                if f.suffix.lower() not in (".mp4", ".mkv", ".webm", ".m4v", ".mov"):
                    continue
                count += 1
                for m in MEDIATHEK_CODE_RE.finditer(f.stem):
                    owned_codes.add(m.group(1).lower())
                stem = re.sub(r"\s*\[[^\]]+\]\s*$", "", f.stem)
                owned_titles.add(norm_title(stem))
                owned_titles.add(norm_title(f.stem))
    except OSError:
        pass

    if MEDIATHEK_ARCHIVE_FILE.exists():
        try:
            for line in MEDIATHEK_ARCHIVE_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                parts = s.split("\t")
                if parts and parts[0].strip():
                    owned_codes.add(parts[0].strip().lower())
                if len(parts) >= 2 and parts[1].strip():
                    owned_codes.add(parts[1].strip())
                if len(parts) >= 3 and parts[2].strip():
                    owned_titles.add(norm_title(parts[2]))
        except OSError:
            pass

    return owned_codes, owned_titles, count


def _pick_video_url(r: Dict[str, Any]) -> Tuple[str, str]:
    """Returns (url, quality_label), preferring direct HD MP4 over HLS m3u8."""
    candidates = [
        (r.get("url_video_hd") or "", "HD"),
        (r.get("url_video") or "", "SD/HD"),
        (r.get("url_video_low") or "", "Low"),
    ]
    # Prefer direct mp4 first
    for url, label in candidates:
        if url and ".mp4" in url.lower().split("?")[0]:
            return url, label
    for url, label in candidates:
        if url:
            return url, ("HLS" if ".m3u8" in url.lower() else label)
    return "", ""


def _parse_item(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    vid_url, quality = _pick_video_url(r)
    if not vid_url:
        return None
    title = (r.get("title") or "").strip()
    topic = (r.get("topic") or "").strip()
    channel = (r.get("channel") or "").strip()
    if not title:
        return None
    if SKIP_TITLE_PATTERNS.search(title):
        return None

    item_id = (r.get("id") or "").strip()
    if not item_id:
        item_id = f"{channel}:{norm_title(title)}"

    desc = re.sub(r"\s+", " ", (r.get("description") or "")).strip()
    duration = int(r.get("duration") or 0)
    timestamp = int(r.get("timestamp") or 0)
    size = int(r.get("size") or 0)

    return {
        "item_id": item_id,
        "code": mediathek_code(item_id),
        "title": title,
        "topic": topic,
        "channel": channel,
        "description": desc[:620],
        "duration": duration,
        "timestamp": timestamp,
        "size_estimate": size,
        "quality": quality,
        "video_url": vid_url,
        "website_url": (r.get("url_website") or "").strip(),
    }


async def _run_mv_query(
    client: httpx.AsyncClient,
    payload: Dict[str, Any],
) -> List[Dict[str, Any]]:
    import json

    cache_key = json.dumps(payload, sort_keys=True)
    now = time.time()
    cached = _QUERY_CACHE.get(cache_key)
    if cached and (now - cached[0]) < QUERY_TTL:
        return cached[1]

    r = await client.post(
        MEDIATHEK_API,
        content=json.dumps(payload),
        headers={"Content-Type": "text/plain", "User-Agent": USER_AGENT},
        timeout=15.0,
    )
    r.raise_for_status()
    data = r.json()
    raw_rows = (data.get("result") or {}).get("results") or []
    items = []
    for row in raw_rows:
        parsed = _parse_item(row)
        if parsed:
            items.append(parsed)
    _QUERY_CACHE[cache_key] = (now, items)
    return items


async def discover_items(
    channel: str = "all",
    topic: str = "all",
    duration: str = "all",
    query: str = "",
    exclude_ids: Optional[Set[str]] = None,
    limit: int = 24,
) -> Dict[str, Any]:
    exclude_ids = exclude_ids or set()
    owned_codes, owned_titles, owned_count = scan_existing_videos()

    channels = CHANNEL_MAP.get(channel, CHANNEL_MAP["all"])
    dur_min, dur_max = DURATION_RANGES.get(duration, DURATION_RANGES["all"])
    if query.strip():
        dur_min = 120 if duration == "all" else dur_min

    topic_q = TOPIC_QUERIES.get(topic, "")
    search_q = query.strip()

    queries: List[Dict[str, Any]] = []
    if len(channels) == 1:
        queries.append({"fields": ["channel"], "query": channels[0]})
    if topic_q:
        queries.append({"fields": ["title", "topic", "description"], "query": topic_q})
    if search_q:
        queries.append({"fields": ["title", "topic", "description"], "query": search_q})

    results: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()
    seen_titles: Set[str] = set()

    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, follow_redirects=True) as client:
        # When browsing "all" channels without a specific single channel, interleave top public broadcasters
        if len(channels) > 1 and not search_q:
            per_ch_size = max(18, (limit * 2) // len(channels))
            batches: List[List[Dict[str, Any]]] = []
            for ch in channels:
                q_list = [{"fields": ["channel"], "query": ch}]
                if topic_q:
                    q_list.append({"fields": ["title", "topic", "description"], "query": topic_q})
                payload: Dict[str, Any] = {
                    "queries": q_list,
                    "sortBy": "timestamp",
                    "sortOrder": "desc",
                    "future": False,
                    "offset": 0,
                    "size": per_ch_size,
                    "duration_min": dur_min,
                }
                if dur_max is not None:
                    payload["duration_max"] = dur_max
                try:
                    batches.append(await _run_mv_query(client, payload))
                except Exception:
                    batches.append([])

            max_len = max((len(b) for b in batches), default=0)
            merged: List[Dict[str, Any]] = []
            for idx in range(max_len):
                for b in batches:
                    if idx < len(b):
                        merged.append(b[idx])
        else:
            payload = {
                "queries": queries,
                "sortBy": "timestamp",
                "sortOrder": "desc",
                "future": False,
                "offset": 0,
                "size": 80,
                "duration_min": dur_min,
            }
            if dur_max is not None:
                payload["duration_max"] = dur_max
            try:
                merged = await _run_mv_query(client, payload)
            except Exception:
                merged = []

    for item in merged:
        if len(results) >= limit:
            break
        iid = item["item_id"]
        code = item.get("code") or mediathek_code(iid)
        nt = norm_title(item["title"])
        if iid in exclude_ids or iid in seen_ids or iid in owned_codes or code in owned_codes:
            continue
        if nt in owned_titles or nt in seen_titles:
            continue
        if not search_q and (
            SKIP_TOPIC_PATTERNS.search(item["topic"]) or SKIP_TOPIC_PATTERNS.search(item["title"])
        ):
            continue
        # Only keep allowed channels if user searched across "all"
        if channel == "all" and search_q and item["channel"] in ("ARTE.FR",):
            continue
        seen_ids.add(iid)
        seen_titles.add(nt)
        results.append(item)

    return {
        "items": results,
        "owned_count": owned_count,
    }


def _is_allowed_website(url: str) -> bool:
    try:
        p = urlparse(url)
        if p.scheme not in ("http", "https"):
            return False
        host = (p.hostname or "").lower()
        return any(host == d or host.endswith("." + d) for d in ALLOWED_HOSTS)
    except Exception:
        return False


async def fetch_og_image(website_url: str) -> str:
    if not website_url or not _is_allowed_website(website_url):
        return ""
    now = time.time()
    cached = _THUMB_CACHE.get(website_url)
    if cached and (now - cached[0]) < THUMB_TTL:
        return cached[1]

    img = ""
    try:
        async with httpx.AsyncClient(
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"},
            follow_redirects=True,
            timeout=6.0,
        ) as client:
            async with client.stream("GET", website_url) as resp:
                if resp.status_code == 200:
                    chunks = []
                    total = 0
                    async for chunk in resp.aiter_bytes():
                        chunks.append(chunk)
                        total += len(chunk)
                        if total >= 90_000:
                            break
                    text = b"".join(chunks).decode("utf-8", "ignore")
                    m = re.search(
                        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)',
                        text,
                        re.I,
                    ) or re.search(
                        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
                        text,
                        re.I,
                    )
                    if m:
                        img = html.unescape(m.group(1)).strip()
    except Exception:
        img = ""

    _THUMB_CACHE[website_url] = (now, img)
    return img
