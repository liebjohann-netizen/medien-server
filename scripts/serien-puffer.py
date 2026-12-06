#!/usr/bin/env python3
"""
Serien-Puffer: lädt Mediathek-Serien (ARD, ZDF, arte …) folgenweise nach ~/Medien/YouTube/Serien/<Serie>/.

Pro Serie ein Ordner mit .serie.json ({"query": "Babylon Berlin", "delivered": ["S01E01", …]}).
Regel: Solange noch keine Folge geschaut ist, liegt nur Folge 1 bereit. Ist eine Folge geschaut
(die App löscht sie danach, Syncthing gibt das an den Server weiter), liegen immer 3 bereit:
die aktuelle und die nächsten zwei.

  serien-puffer.py                     # alle Serien auffüllen (Timer)
  serien-puffer.py --add "Babylon Berlin"
  serien-puffer.py --selftest

Quelle: MediathekViewWeb (öffentlich-rechtliche Mediatheken). Dateien heißen "S01E01 - Titel.mp4",
OfflineMedia sortiert danach und zeigt sie in der Rubrik "Serien".
"""

import json
import os
import re
import sys
import urllib.request
from collections import Counter
from pathlib import Path

SERIES_ROOT = Path(os.environ.get("MEDIEN_DIR", Path.home() / "Medien")) / "YouTube" / "Serien"
API = "https://mediathekviewweb.de/api/query"
UA = "medien-server-serienpuffer/1.0"
START, RUNNING = 1, 3          # bereitliegende Folgen: vor der ersten / ab der ersten geschauten
SKIP = ("audiodeskription", "gebärdensprache", "originalversion", "klare sprache", "doku", "making-of", "trailer")
EP_RE = re.compile(r"\(S(\d+)/E(\d+)\)")


def http(url: str, data: bytes | None = None, headers: dict | None = None, timeout: int = 30):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **(headers or {})})
    return urllib.request.urlopen(req, timeout=timeout)


def fetch_results(query: str) -> list[dict]:
    q = {"queries": [{"fields": ["topic"], "query": query}], "size": 1000, "duration_min": 900, "future": False}
    with http(API, json.dumps(q).encode(), {"Content-Type": "text/plain"}) as r:
        return json.load(r)["result"]["results"]


def episodes(results: list[dict], query: str) -> dict[str, dict]:
    """Reine Logik: {"S01E01": {"url", "title", "website"}}, eine Fassung pro Folge."""
    plain = [x for x in results
             if x.get("topic", "").strip().lower() == query.strip().lower()
             and EP_RE.search(x.get("title", ""))
             and not any(s in x["title"].lower() for s in SKIP)]
    main_channel = Counter(x["channel"] for x in plain).most_common(1)
    main_channel = main_channel[0][0] if main_channel else ""
    out: dict[str, dict] = {}
    for x in sorted(plain, key=lambda x: x["channel"] != main_channel):
        m = EP_RE.search(x["title"])
        key = f"S{int(m.group(1)):02d}E{int(m.group(2)):02d}"
        url = x.get("url_video_hd") or x.get("url_video") or ""
        if key in out or not url:
            continue
        name = EP_RE.sub("", x["title"])
        name = re.sub(r"^Folge \d+( · Staffel \d+)?\s*[|:]?\s*", "", name).replace(query, "").strip(" |·:-")
        out[key] = {"url": url, "title": name or query, "website": x.get("url_website", "")}
    return out


def plan(available: dict[str, dict], delivered: list[str], local_keys: set[str]) -> list[str]:
    """Reine Logik: welche Folgen jetzt geladen werden sollen."""
    watched = set(delivered) - local_keys
    target = RUNNING if watched else START
    todo = [k for k in sorted(available) if k not in delivered]
    return todo[:max(0, target - len(local_keys))]


def safe(text: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', " ", text).strip()[:90]


def download(ep: dict, key: str, folder: Path) -> None:
    target = folder / f"{key} - {safe(ep['title'])}.mp4"
    part = target.with_suffix(".part")
    with http(ep["url"], timeout=120) as r, open(part, "wb") as fh:
        while chunk := r.read(1 << 20):
            fh.write(chunk)
    part.rename(target)
    try:  # Vorschaubild von der Mediathek-Seite (og:image), wie MediathekSwipe
        html = http(ep["website"], timeout=20).read(400_000).decode("utf-8", "ignore")
        m = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', html)
        if m:
            with http(m.group(1).replace("&amp;", "&"), timeout=20) as r:
                target.with_suffix(".jpg").write_bytes(r.read())
    except Exception:
        pass
    print(f"  geladen: {target.name}")


def refill(folder: Path) -> None:
    cfg_file = folder / ".serie.json"
    cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    local = {f.name[:6] for f in folder.glob("S??E?? - *.mp4")}
    available = episodes(fetch_results(cfg["query"]), cfg["query"])
    todo = plan(available, cfg.get("delivered", []), local)
    print(f"{folder.name}: {len(local)} bereit, {len(available)} in der Mediathek, lade {todo or 'nichts'}")
    for key in todo:
        download(available[key], key, folder)
        cfg.setdefault("delivered", []).append(key)
        cfg_file.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")


def add(query: str) -> None:
    available = episodes(fetch_results(query), query)
    if "S01E01" not in available:
        sys.exit(f'"{query}": Folge 1 ist gerade nicht in der Mediathek ({len(available)} Folgen gefunden).')
    folder = SERIES_ROOT / safe(query)
    folder.mkdir(parents=True, exist_ok=True)
    cfg_file = folder / ".serie.json"
    if not cfg_file.exists():
        cfg_file.write_text(json.dumps({"query": query, "delivered": []}, ensure_ascii=False), encoding="utf-8")
    print(f'"{query}" angelegt: {len(available)} Folgen verfügbar.')
    refill(folder)


def _selftest() -> None:
    r = lambda t, ch="ARD", topic="Babylon Berlin": {"topic": topic, "title": t, "channel": ch, "url_video_hd": "u:" + t, "url_website": ""}
    res = [r("Folge 1 · Staffel 1 | Babylon Berlin  (S01/E01)"), r("Folge 1 · Staffel 1 | Babylon Berlin  (S01/E01) (Audiodeskription)"),
           r("Babylon Berlin - Die Doku - Wie die Demokratie unterging (S05/E09)", "SWR"), r("Folge 2 (S01/E02)", "3Sat"),
           r("Folge 2 (S01/E02)"), r("Folge 10: Walzing Mathilde (S01/E10)"), r("Anderes (S01/E03)", topic="Babylon Berlin Doku")]
    eps = episodes(res, "Babylon Berlin")
    assert sorted(eps) == ["S01E01", "S01E02", "S01E10"], sorted(eps)
    assert eps["S01E01"]["title"] == "Babylon Berlin" and eps["S01E10"]["title"] == "Walzing Mathilde"
    assert eps["S01E02"]["url"] == "u:Folge 2 (S01/E02)" and "(Audio" not in eps["S01E01"]["url"]
    av = {k: {} for k in ["S01E01", "S01E02", "S01E03", "S01E04", "S01E05"]}
    assert plan(av, [], set()) == ["S01E01"]                                  # neu: nur Folge 1
    assert plan(av, ["S01E01"], {"S01E01"}) == []                             # Folge 1 noch nicht geschaut
    assert plan(av, ["S01E01"], set()) == ["S01E02", "S01E03", "S01E04"]       # Folge 1 geschaut → 3 bereit
    assert plan(av, ["S01E01", "S01E02", "S01E03", "S01E04"], {"S01E03", "S01E04"}) == ["S01E05"]
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        _selftest()
    elif "--add" in sys.argv:
        add(sys.argv[sys.argv.index("--add") + 1])
    else:
        for d in sorted(SERIES_ROOT.glob("*/.serie.json")):
            try:
                refill(d.parent)
            except Exception as e:
                print(f"{d.parent.name}: Fehler {e}")
