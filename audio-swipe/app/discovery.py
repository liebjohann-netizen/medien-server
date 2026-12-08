import asyncio
import hashlib
import html
import json
import os
import random
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
import feedparser
import httpx

USER_AGENT = "AudioSwipe/1.0 (+http://localhost:8083)"
PODCASTS_DIR = Path(os.environ.get("PODCASTS_DIR", "/podcasts"))
AUDIOBOOKS_DIR = Path(os.environ.get("AUDIOBOOKS_DIR", "/audiobooks"))
AUDIO_CODE_RE = re.compile(r"\[((?:as|lv|ep)-[a-z0-9]+)\]", re.I)

# Simple in-memory caches (TTL seconds)
_DISCOVERY_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_PREVIEW_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
DISCOVERY_TTL = 600
PREVIEW_TTL = 900

# Curated starter gems so the deck always feels great right away (DE + EN)
CURATED_ITEMS: List[Dict[str, Any]] = [
    {
        "feed_url": "https://www1.wdr.de/mediathek/audio/wdr/babylon-berlin/babylon-berlin-hoerspiel-102.podcast",
        "title": "Das Hörspiel zu Babylon Berlin (Der nasse Fisch)",
        "author": "WDR / Radio Bremen / rbb",
        "artwork": "",
        "language": "de",
        "category": "hoerspiel",
        "genre": "Krimi",
        "source": "ARD / WDR",
        "description": "Kommissar Gereon Rath im Berlin der 1920er Jahre – hochkarätig besetzte Mehrteiler-Hörspielserie nach Volker Kutscher.",
        "source_url": "https://www.ardsounds.de/rubrik/hoerspiel-112/",
        "episode_count": 8,
        "recommended_mode": "series",
    },
    {
        "feed_url": "https://www1.wdr.de/mediathek/audio/wdr/ewaldheine/daemonenjaeger-hoerspiel-100.podcast",
        "title": "Dämonenjäger Ewald Heine – Grusel-Hörspiel-Serie",
        "author": "WDR",
        "artwork": "",
        "language": "de",
        "category": "hoerspiel",
        "genre": "Fantasy & Horror",
        "source": "ARD / WDR",
        "description": "Atmosphärische deutsche Mystery- und Grusel-Hörspielserie vom WDR mit durchgehender Handlung.",
        "source_url": "https://www.ardsounds.de/rubrik/hoerspiel-112/",
        "episode_count": 10,
        "recommended_mode": "series",
    },
    {
        "feed_url": "https://www1.wdr.de/mediathek/audio/1live/1live-krimi/krimi-podcast-102.podcast",
        "title": "Knallhart – ARD Thriller- & Krimi-Hörspiele",
        "author": "1LIVE / ARD",
        "artwork": "",
        "language": "de",
        "category": "hoerspiel",
        "genre": "Krimi",
        "source": "ARD / 1LIVE",
        "description": "Spannende Thriller, Psychokrimis und Serien-Hörspiele der ARD – regelmäßig neue Produktionen.",
        "source_url": "https://www.ardsounds.de/rubrik/hoerspiel-112/",
        "episode_count": 30,
        "recommended_mode": "latest",
    },
    {
        "feed_url": "https://www1.wdr.de/mediathek/audio/hoerspiel-speicher/wdr_hoerspielspeicher150.podcast",
        "title": "ARD Hörspiel (WDR Hörspielspeicher)",
        "author": "ARD / WDR",
        "artwork": "",
        "language": "de",
        "category": "hoerspiel",
        "genre": "Krimi",
        "source": "ARD / WDR",
        "description": "Der große Hörspielspeicher der ARD: Krimis, Sci-Fi, Gesellschaftsdramen und Klassiker in Studioqualität.",
        "source_url": "https://www.ardsounds.de/rubrik/hoerspiel-112/",
        "episode_count": 40,
        "recommended_mode": "latest",
    },
    {
        "feed_url": "https://feeds.megaphone.fm/wolf359radio",
        "title": "Wolf 359",
        "author": "Kinda Evil Genius Productions",
        "artwork": "https://is1-ssl.mzstatic.com/image/thumb/Podcasts5/v4/d6/af/60/d6af60d2-cf8d-7cfe-1499-2dae208d535f/mza_187903058843893414.jpg/600x600bb.jpg",
        "language": "en",
        "category": "hoerspiel",
        "genre": "Sci-Fi",
        "source": "Audio Drama (EN)",
        "description": "Cult-classic sci-fi audio drama aboard the U.S.S. Hephaestus space station — starts funny, evolves into an gripping serialized thriller.",
        "source_url": "https://wolf359.fm/",
        "episode_count": 100,
        "recommended_mode": "series",
    },
    {
        "feed_url": "https://feeds.acast.com/public/shows/b6085bcd-3542-4a43-b6a8-021e3fd251b8",
        "title": "The Magnus Archives",
        "author": "Rusty Quill",
        "artwork": "https://is1-ssl.mzstatic.com/image/thumb/Podcasts115/v4/01/2b/f6/012bf6cf-da73-11a8-4666-d65ad58dcea5/mza_1748774726906212092.jpg/600x600bb.jpg",
        "language": "en",
        "category": "hoerspiel",
        "genre": "Fantasy & Horror",
        "source": "Audio Drama (EN)",
        "description": "Award-winning horror & mystery fiction podcast following the head archivist of the Magnus Institute as strange statements connect into a deeper conspiracy.",
        "source_url": "https://rustyquill.com/show/the-magnus-archives/",
        "episode_count": 200,
        "recommended_mode": "series",
    },
    {
        "feed_url": "https://feeds.megaphone.fm/GLSS8724189069",
        "title": "Midnight Burger",
        "author": "Business Goose Media",
        "artwork": "https://is1-ssl.mzstatic.com/image/thumb/Podcasts211/v4/c9/78/c6/c978c676-3f83-d8dd-b4dc-e4af52c6d378/mza_14142057309899933175.jpeg/600x600bb.jpg",
        "language": "en",
        "category": "hoerspiel",
        "genre": "Sci-Fi",
        "source": "Audio Drama (EN)",
        "description": "A time-traveling, dimension-spanning diner opens at 6 AM somewhere in the universe. Full-cast sci-fi comedy audio drama.",
        "source_url": "https://www.weopenatsix.com/",
        "episode_count": 155,
        "recommended_mode": "series",
    },
    {
        "feed_url": "https://feeds.megaphone.fm/NSR5430340583",
        "title": "Sherlock Holmes Short Stories",
        "author": "NOISER",
        "artwork": "https://is1-ssl.mzstatic.com/image/thumb/Podcasts221/v4/b3/75/d5/b375d53e-bc60-b527-86e4-a7d7b1bf0d03/mza_4918920429805582688.jpeg/600x600bb.jpg",
        "language": "en",
        "category": "hoerspiel",
        "genre": "Krimi",
        "source": "Audio Drama (EN)",
        "description": "Atmospheric English readings and audio adaptations of classic Sherlock Holmes mysteries with rich sound design.",
        "source_url": "https://www.noiser.com/sherlock-holmes-short-stories",
        "episode_count": 125,
        "recommended_mode": "series",
    },
    {
        "feed_url": "https://www1.wdr.de/mediathek/audio/wdr/the-belles/the-belles-100.podcast",
        "title": "The Belles – Fantasy-Hörspiel-Serie",
        "author": "WDR",
        "artwork": "",
        "language": "de",
        "category": "hoerspiel",
        "genre": "Fantasy & Horror",
        "source": "ARD / WDR",
        "description": "Aufwendig produzierte Fantasy-Hörspiel-Serie in einer Welt voller Schönheitsmagie und Intrigen.",
        "source_url": "https://www.ardsounds.de/rubrik/hoerspiel-112/",
        "episode_count": 12,
        "recommended_mode": "series",
    },
]

# Search queries per (language, category, genre) for Apple Podcasts Search API
ITUNES_QUERIES: Dict[Tuple[str, str], List[Tuple[str, str, str, str]]] = {
    # (term, country, category_tag, default_mode)
    ("de", "hoerspiel"): [
        ("Hörspiel Serie WDR", "de", "hoerspiel", "series"),
        ("ARD Hörspiel Krimi", "de", "hoerspiel", "latest"),
        ("Hörspiel Sci-Fi Thriller", "de", "hoerspiel", "series"),
        ("Hörspielprojekt", "de", "hoerspiel", "series"),
        ("Radio Tatort Hörspiel", "de", "hoerspiel", "latest"),
    ],
    ("en", "hoerspiel"): [
        ("audio drama sci-fi fiction", "us", "hoerspiel", "series"),
        ("full cast audio drama thriller mystery", "us", "hoerspiel", "series"),
        ("fantasy horror audio drama podcast", "us", "hoerspiel", "series"),
        ("Wolf 359 Magnus Archives Midnight Burger", "us", "hoerspiel", "series"),
    ],
    ("de", "podcast"): [
        ("Wissen Geschichte Wissenschaft Podcast", "de", "podcast", "latest"),
        ("True Crime Krimi Podcast deutsch", "de", "podcast", "latest"),
        ("Technik KI Informatik Podcast deutsch", "de", "podcast", "latest"),
        ("Comedy Unterhaltung Podcast deutsch", "de", "podcast", "latest"),
    ],
    ("en", "podcast"): [
        ("science history storytelling podcast", "us", "podcast", "latest"),
        ("investigative mystery thriller podcast", "us", "podcast", "latest"),
        ("technology AI software podcast", "us", "podcast", "latest"),
        ("philosophy psychology deep dive podcast", "us", "podcast", "latest"),
    ],
}

GENRE_TERMS: Dict[str, Dict[str, str]] = {
    "scifi": {"de": "Sci-Fi Mystery Hörspiel", "en": "sci-fi mystery audio drama"},
    "krimi": {"de": "Krimi Thriller Hörspiel", "en": "crime thriller mystery audio drama"},
    "fantasy": {"de": "Fantasy Horror Grusel Hörspiel", "en": "fantasy horror audio drama"},
    "wissen": {"de": "Wissen Geschichte Wissenschaft", "en": "history science documentary"},
    "comedy": {"de": "Comedy Satire Unterhaltung", "en": "comedy fiction humor"},
    "tech": {"de": "Technik KI Software", "en": "technology software engineering"},
}


def strip_html(text: str) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"<[^>]+>", " ", text)
    cleaned = html.unescape(cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _norm_url(url: str) -> str:
    s = (url or "").strip().rstrip("/").lower()
    s = re.sub(r"^https?://", "", s)
    return s


def norm_audio_title(text: str) -> str:
    s = AUDIO_CODE_RE.sub("", text or "").lower()
    s = re.sub(r"[^a-z0-9äöüß]+", " ", s).strip()
    return s


def show_code_from_url(feed_url: str) -> str:
    raw = (feed_url or "").strip()
    m = re.search(r"librivox\.org/rss/(\d+)", raw, re.I)
    if m:
        return f"lv-{m.group(1)}"
    digest = hashlib.sha1(_norm_url(raw).encode("utf-8", "ignore")).hexdigest()[:10]
    return f"as-{digest}"


def scan_existing_audio_shows() -> Tuple[Set[str], Set[str], Set[str]]:
    """Scans PODCASTS_DIR and AUDIOBOOKS_DIR (folders, .show-meta.json, .downloaded-ids.txt).

    Returns (owned_codes, owned_norm_urls, owned_norm_titles).
    """
    owned_codes: Set[str] = set()
    owned_urls: Set[str] = set()
    owned_titles: Set[str] = set()

    for root in (PODCASTS_DIR, AUDIOBOOKS_DIR):
        if not root.exists():
            continue
        # 1) Permanent archive .downloaded-ids.txt
        arch = root / ".downloaded-ids.txt"
        if arch.exists():
            try:
                for line in arch.read_text(encoding="utf-8", errors="ignore").splitlines():
                    s = line.strip()
                    if not s or s.startswith("#"):
                        continue
                    parts = s.split("\t")
                    code = parts[0].strip().lower()
                    if code:
                        owned_codes.add(code)
                    if len(parts) >= 2 and parts[1].strip():
                        owned_urls.add(_norm_url(parts[1]))
                    if len(parts) >= 3 and parts[2].strip():
                        nt = norm_audio_title(parts[2])
                        if nt:
                            owned_titles.add(nt)
            except OSError:
                pass

        # 2) Existing show directories & .show-meta.json
        try:
            for entry in root.iterdir():
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                nt = norm_audio_title(entry.name)
                if nt:
                    owned_titles.add(nt)
                for m in AUDIO_CODE_RE.finditer(entry.name):
                    owned_codes.add(m.group(1).lower())
                meta_file = entry / ".show-meta.json"
                if meta_file.exists():
                    try:
                        meta = json.loads(meta_file.read_text(encoding="utf-8"))
                        if meta.get("code"):
                            owned_codes.add(str(meta["code"]).lower())
                        if meta.get("feed_url"):
                            owned_urls.add(_norm_url(str(meta["feed_url"])))
                        if meta.get("title"):
                            mt = norm_audio_title(str(meta["title"]))
                            if mt:
                                owned_titles.add(mt)
                    except Exception:
                        pass
        except OSError:
            pass

    return owned_codes, owned_urls, owned_titles


async def _fetch_itunes(
    client: httpx.AsyncClient,
    term: str,
    country: str = "de",
    limit: int = 18,
    category_tag: str = "podcast",
    recommended_mode: str = "series",
) -> List[Dict[str, Any]]:
    try:
        r = await client.get(
            "https://itunes.apple.com/search",
            params={
                "term": term,
                "media": "podcast",
                "country": country,
                "limit": limit,
            },
            timeout=12.0,
        )
        r.raise_for_status()
        data = r.json()
    except Exception:
        return []

    out: List[Dict[str, Any]] = []
    lang = "de" if country == "de" else "en"
    for item in data.get("results", []):
        feed_url = (item.get("feedUrl") or "").strip()
        if not feed_url or not feed_url.startswith("http"):
            continue
        genres = [g for g in (item.get("genres") or []) if g.lower() != "podcasts"]
        primary_genre = genres[0] if genres else (item.get("primaryGenreName") or "Podcast")
        is_fiction = any(
            kw in (" ".join(genres) + " " + (item.get("collectionName") or "")).lower()
            for kw in ("fiction", "drama", "hörspiel", "hoerspiel", "krimi", "thriller", "sci-fi", "fantasy")
        )
        cat = "hoerspiel" if (category_tag == "hoerspiel" or is_fiction) else "podcast"
        mode = "series" if cat == "hoerspiel" else recommended_mode
        out.append(
            {
                "feed_url": feed_url,
                "title": item.get("collectionName") or item.get("trackName") or "Unbekannt",
                "author": item.get("artistName") or "",
                "artwork": item.get("artworkUrl600") or item.get("artworkUrl100") or "",
                "language": lang,
                "category": cat,
                "genre": primary_genre,
                "source": "Apple Podcasts" + (" DE" if lang == "de" else " EN"),
                "source_url": item.get("collectionViewUrl") or item.get("trackViewUrl") or "",
                "description": "",
                "episode_count": item.get("trackCount") or 0,
                "recommended_mode": mode,
            }
        )
    return out


async def _fetch_librivox(
    client: httpx.AsyncClient,
    language: str = "all",
    query: str = "",
    limit: int = 20,
) -> List[Dict[str, Any]]:
    params: Dict[str, Any] = {
        "format": "json",
        "limit": limit,
        "offset": 0 if query else random.choice([0, 20, 40, 80, 120]),
    }
    if query:
        params["title"] = f"^{query}"
    try:
        r = await client.get(
            "https://librivox.org/api/feed/audiobooks/",
            params=params,
            timeout=12.0,
        )
        if r.status_code == 404:
            return []
        r.raise_for_status()
        data = r.json()
    except Exception:
        return []

    out: List[Dict[str, Any]] = []
    for b in data.get("books") or []:
        rss = (b.get("url_rss") or "").strip()
        if not rss:
            continue
        book_lang_raw = (b.get("language") or "").lower()
        if "german" in book_lang_raw or "deutsch" in book_lang_raw:
            book_lang = "de"
        elif "english" in book_lang_raw:
            book_lang = "en"
        else:
            continue
        if language == "de" and book_lang != "de":
            continue
        if language == "en" and book_lang != "en":
            continue
        authors = b.get("authors") or []
        author_names = ", ".join(
            f"{a.get('first_name', '')} {a.get('last_name', '')}".strip()
            for a in authors
            if isinstance(a, dict)
        ).strip()
        totaltime = b.get("totaltime") or ""
        desc = strip_html(b.get("description") or "")
        if totaltime:
            desc = f"Laufzeit: {totaltime} · {desc}" if desc else f"Komplettes gemeinfreies Hörbuch ({totaltime})"
        out.append(
            {
                "feed_url": rss,
                "title": b.get("title") or "Hörbuch",
                "author": author_names or "LibriVox",
                "artwork": "",
                "language": book_lang,
                "category": "hoerbuch",
                "genre": "Hörbuch / Klassiker",
                "source": "LibriVox (Gratis)",
                "source_url": b.get("url_librivox") or b.get("url_other") or b.get("url_text_source") or "",
                "total_duration_text": totaltime,
                "description": desc[:420],
                "episode_count": int(b.get("num_sections") or 0),
                "recommended_mode": "series",
            }
        )
    return out


async def discover_cards(
    language: str = "all",
    category: str = "all",
    genre: str = "all",
    query: str = "",
    exclude_urls: Optional[set] = None,
    exclude_titles: Optional[set] = None,
    limit: int = 40,
) -> List[Dict[str, Any]]:
    owned_codes, owned_urls, owned_titles = scan_existing_audio_shows()
    exclude = {_norm_url(u) for u in (exclude_urls or set())} | owned_urls
    excl_codes = {show_code_from_url(u) for u in (exclude_urls or set()) if u} | owned_codes
    excl_titles = {norm_audio_title(t) for t in (exclude_titles or set()) if t} | owned_titles
    cache_key = f"{language}|{category}|{genre}|{query.strip().lower()}"
    now = time.time()

    cached = _DISCOVERY_CACHE.get(cache_key)
    if cached and (now - cached[0]) < DISCOVERY_TTL:
        pool = list(cached[1])
    else:
        pool = []
        langs = ["de", "en"] if language == "all" else [language]
        cats = ["hoerspiel", "podcast", "hoerbuch"] if category == "all" else [category]

        async with httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT}, follow_redirects=True
        ) as client:
            tasks = []

            if query.strip():
                q = query.strip()
                for lg in langs:
                    country = "de" if lg == "de" else "us"
                    if "hoerspiel" in cats or "podcast" in cats:
                        tasks.append(
                            _fetch_itunes(
                                client,
                                q,
                                country=country,
                                limit=20,
                                category_tag="hoerspiel" if category == "hoerspiel" else "podcast",
                            )
                        )
                if "hoerbuch" in cats:
                    tasks.append(_fetch_librivox(client, language=language, query=q, limit=15))
            else:
                # Include curated items when browsing without search query
                if genre == "all" or genre in ("scifi", "krimi", "fantasy"):
                    for c_item in CURATED_ITEMS:
                        if c_item["language"] in langs and c_item["category"] in cats:
                            if genre == "all" or genre in c_item["genre"].lower():
                                pool.append(dict(c_item))

                if genre != "all" and genre in GENRE_TERMS:
                    for lg in langs:
                        term = GENRE_TERMS[genre].get(lg, genre)
                        country = "de" if lg == "de" else "us"
                        if "hoerspiel" in cats or "podcast" in cats:
                            tasks.append(
                                _fetch_itunes(
                                    client,
                                    term,
                                    country=country,
                                    limit=20,
                                    category_tag="hoerspiel" if category == "hoerspiel" else "podcast",
                                )
                            )
                else:
                    for lg in langs:
                        for cat in cats:
                            if cat in ("hoerspiel", "podcast"):
                                q_list = ITUNES_QUERIES.get((lg, cat), [])
                                for term, country, cat_tag, rec_mode in q_list[:3]:
                                    tasks.append(
                                        _fetch_itunes(
                                            client,
                                            term,
                                            country=country,
                                            limit=12,
                                            category_tag=cat_tag,
                                            recommended_mode=rec_mode,
                                        )
                                    )
                if "hoerbuch" in cats and genre in ("all", "scifi", "krimi", "fantasy", "wissen"):
                    tasks.append(_fetch_librivox(client, language=language, limit=18))

            results = await asyncio.gather(*tasks, return_exceptions=True)
            for res in results:
                if isinstance(res, list):
                    pool.extend(res)

        # Deduplicate while preserving curated gems first, then light shuffle
        seen: set = set()
        deduped: List[Dict[str, Any]] = []
        for item in pool:
            nu = _norm_url(item.get("feed_url", ""))
            if not nu or nu in seen:
                continue
            seen.add(nu)
            deduped.append(item)

        if not query.strip() and len(deduped) > 6:
            head = deduped[:4]
            tail = deduped[4:]
            random.shuffle(tail)
            deduped = head + tail

        _DISCOVERY_CACHE[cache_key] = (now, deduped)
        pool = list(deduped)

    filtered: List[Dict[str, Any]] = []
    seen_titles: Set[str] = set()
    for it in pool:
        fu = it.get("feed_url", "")
        nu = _norm_url(fu)
        code = show_code_from_url(fu)
        nt = norm_audio_title(it.get("title", ""))
        if nu in exclude or code in excl_codes:
            continue
        if nt and (nt in excl_titles or nt in seen_titles):
            continue
        if nt:
            seen_titles.add(nt)
        card = dict(it)
        card["code"] = code
        filtered.append(card)
        if len(filtered) >= limit:
            break
    return filtered


def _extract_audio_enclosure(entry: Any) -> Tuple[str, str]:
    enclosures = entry.get("enclosures") or []
    for enc in enclosures:
        href = enc.get("href") or enc.get("url") or ""
        if href:
            return href, enc.get("type") or "audio/mpeg"
    for link in entry.get("links") or []:
        if link.get("rel") == "enclosure" and link.get("href"):
            return link["href"], link.get("type") or "audio/mpeg"
    return "", ""


def parse_duration_secs(raw: Any) -> int:
    if raw is None:
        return 0
    s = str(raw).strip()
    if not s:
        return 0
    if s.isdigit():
        return int(s)
    parts = s.split(":")
    try:
        nums = [int(float(p)) for p in parts]
        if len(nums) == 3:
            return nums[0] * 3600 + nums[1] * 60 + nums[2]
        if len(nums) == 2:
            return nums[0] * 60 + nums[1]
        if len(nums) == 1:
            return nums[0]
    except ValueError:
        pass
    return 0


def format_duration(secs: int) -> str:
    if secs <= 0:
        return ""
    hrs, rem = divmod(secs, 3600)
    mins, s = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs} Std. {mins:02d} Min." if mins else f"{hrs} Std."
    if mins > 0:
        return f"{mins} Min." if mins >= 5 else f"{mins}:{s:02d} Min."
    return f"{s} Sek."


def _parse_entry_summary(entry: Any) -> Dict[str, Any]:
    audio_url, audio_type = _extract_audio_enclosure(entry)
    duration_raw = entry.get("itunes_duration") or ""
    duration_secs = parse_duration_secs(duration_raw)
    title = entry.get("title") or "Folge"
    ep_type = str(entry.get("itunes_episodetype") or "full").lower()
    title_low = title.lower()
    is_trailer = (
        ep_type == "trailer"
        or any(kw in title_low for kw in ("trailer", "teaser", "vorschau", "promo"))
        or (0 < duration_secs < 240)
    )
    pub = entry.get("published") or entry.get("updated") or ""
    ts = 0.0
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        try:
            ts = time.mktime(parsed)
        except Exception:
            ts = 0.0
    return {
        "title": title,
        "audio_url": audio_url,
        "audio_type": audio_type,
        "duration": format_duration(duration_secs) or str(duration_raw),
        "duration_secs": duration_secs,
        "is_trailer": is_trailer,
        "link": entry.get("link") or "",
        "published": pub,
        "published_ts": ts,
        "summary": strip_html(entry.get("summary") or entry.get("subtitle") or "")[:360],
    }


async def inspect_feed_preview(feed_url: str) -> Dict[str, Any]:
    nu = _norm_url(feed_url)
    now = time.time()
    cached = _PREVIEW_CACHE.get(nu)
    if cached and (now - cached[0]) < PREVIEW_TTL:
        return cached[1]

    async with httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=18.0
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

    entries = [_parse_entry_summary(e) for e in (parsed.get("entries") or [])]
    playable = [e for e in entries if e["audio_url"]]

    # Chronological oldest -> newest
    chrono = sorted(playable, key=lambda e: e["published_ts"] or 0.0)
    full_eps = [e for e in chrono if not e["is_trailer"]]
    total_secs = sum(e["duration_secs"] for e in playable)
    full_secs = sum(e["duration_secs"] for e in full_eps)
    has_duration_data = any(e["duration_secs"] > 0 for e in playable)

    trailer_only = (
        len(playable) > 0
        and len(full_eps) == 0
    ) or (
        has_duration_data and total_secs > 0 and total_secs < 480 and len(playable) <= 3
    )

    first_ep = full_eps[0] if full_eps else (chrono[0] if chrono else None)
    latest_ep = full_eps[-1] if full_eps else (chrono[-1] if chrono else None)
    sample_eps = (full_eps[:3] if full_eps else chrono[:3])

    website_url = feed.get("link") or ""
    if not website_url and first_ep and first_ep.get("link"):
        website_url = first_ep["link"]

    result = {
        "feed_url": feed_url,
        "website_url": website_url,
        "title": feed.get("title") or "",
        "author": feed.get("author") or feed.get("itunes_author") or "",
        "artwork": image,
        "description": strip_html(feed.get("subtitle") or feed.get("summary") or feed.get("description") or "")[:600],
        "language": (feed.get("language") or "")[:5].lower(),
        "episode_count": len(playable),
        "full_episode_count": len(full_eps),
        "total_duration_secs": full_secs if full_secs > 0 else total_secs,
        "total_duration_text": format_duration(full_secs if full_secs > 0 else total_secs),
        "trailer_only": trailer_only,
        "sample_episodes": [
            {
                "title": e["title"],
                "duration": e["duration"],
                "is_trailer": e["is_trailer"],
            }
            for e in sample_eps
        ],
        "first_episode": first_ep,
        "latest_episode": latest_ep,
    }
    _PREVIEW_CACHE[nu] = (now, result)
    return result
