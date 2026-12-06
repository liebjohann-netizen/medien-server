#!/usr/bin/env python3
"""
Download-Wächter für MeTube: schützt vor YouTube-Sperren (HTTP 429 / "confirm you're not a bot").

MeTube lädt nur 1 Video gleichzeitig mit ~1 Std. Pause davor (docker-compose.yml).
Blockt YouTube trotzdem, landen alle Videos, die währenddessen drankommen, als
Fehler in "Erledigt" und gehen verloren. Dieser Wächter (Timer alle 10 Min.):

  1. merkt sich die letzte Sperre und wartet danach eine Abkühlzeit ab
     (1 Std., bei erneuter Sperre doppelt so lange, max. 12 Std.),
  2. reiht danach die gesperrten Videos häppchenweise wieder ein
     (höchstens BATCH auf einmal und nur, wenn MeTubes Warteschlange leer ist).

Andere Fehler (Video privat, gelöscht …) fasst er nicht an.
"""

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

METUBE_URL = os.environ.get("METUBE_URL", "http://127.0.0.1:8081")
STATE_FILE = Path(os.environ.get(
    "GUARD_STATE", Path(__file__).resolve().parent.parent / "media-hub" / "state" / "download-guard.json"))
BASE_COOLDOWN = 60 * 60          # 1 Std. nach der ersten Sperre
MAX_COOLDOWN = 12 * 60 * 60
BATCH = 3                        # max. neu eingereihte Videos pro Lauf, nur bei leerer Warteschlange
BLOCK_MARKERS = ("HTTP Error 429", "Too Many Requests", "confirm you", "not a bot", "rate-limited")


def is_block(item: dict) -> bool:
    text = f"{item.get('msg') or ''} {item.get('error') or ''}"
    return item.get("status") == "error" and any(m in text for m in BLOCK_MARKERS)


def plan(history: dict, state: dict, now: float) -> tuple[dict, list[str]]:
    """Reine Logik: neuer Zustand + URLs, die jetzt erneut versucht werden sollen."""
    state = dict(state)
    blocked = [x for x in history.get("done", []) if is_block(x)]
    newest = max((int(x.get("timestamp") or 0) / 1e9 for x in blocked), default=0)
    if newest > state.get("last_block", 0):
        # Neue Sperre: Abkühlzeit verdoppeln, wenn sie kurz nach einem Wiederholversuch kam.
        repeat = newest - state.get("last_retry", 0) < 2 * 60 * 60
        cd = min(state.get("cooldown", BASE_COOLDOWN) * 2, MAX_COOLDOWN) if repeat else BASE_COOLDOWN
        state.update(last_block=newest, cooldown=cd)
    if not blocked or now - state.get("last_block", 0) < state.get("cooldown", BASE_COOLDOWN):
        return state, []
    if history.get("queue"):              # erst nachschieben, wenn MeTube fertig ist
        return state, []
    blocked.sort(key=lambda x: int(x.get("timestamp") or 0))
    state["last_retry"] = now
    return state, [x["url"] for x in blocked[:BATCH]]


def call(path: str, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(METUBE_URL + path, data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


def main() -> int:
    state = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    try:
        history = call("/history")
    except OSError as e:
        print(f"MeTube nicht erreichbar: {e}")
        return 0
    state, urls = plan(history, state, time.time())
    for url in urls:
        res = call("/retry", {"id": url})
        if res.get("status") == "ok":
            call("/delete", {"ids": [url], "where": "done"})  # alten Fehler-Eintrag entfernen
            print(f"Neu eingereiht: {url}")
        else:
            print(f"Wiederholen fehlgeschlagen: {url} ({res.get('msg')})")
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state))
    waiting = sum(1 for x in history.get("done", []) if is_block(x)) - len(urls)
    if waiting > 0:
        left = state.get("last_block", 0) + state.get("cooldown", BASE_COOLDOWN) - time.time()
        print(f"{waiting} gesperrte Videos warten" + (f", Abkühlung noch {int(left // 60)} Min." if left > 0 else ""))
    return 0


def _selftest() -> None:
    e = lambda url, ts, msg="HTTP Error 429: Too Many Requests": {"url": url, "status": "error", "msg": msg, "timestamp": int(ts * 1e9)}
    t0 = 1_000_000.0
    h = {"done": [e("a", t0), e("b", t0 + 1), e("c", t0 + 2, "Video unavailable"), e("d", t0 + 3), e("x", t0 + 4)], "queue": []}
    s, urls = plan(h, {}, t0 + 60)                       # frisch gesperrt → warten
    assert urls == [] and s["cooldown"] == BASE_COOLDOWN
    s, urls = plan(h, s, t0 + BASE_COOLDOWN + 10)        # abgekühlt → älteste 3 Sperr-Fehler, nicht "c"
    assert urls == ["a", "b", "d"], urls
    s2, urls = plan({"done": h["done"], "queue": [1, 2, 3]}, s, t0 + 2 * BASE_COOLDOWN)
    assert urls == []                                    # Warteschlange voll → nichts nachschieben
    h2 = {"done": [e("x", t0 + BASE_COOLDOWN + 100)], "queue": []}
    s3, urls = plan(h2, s, t0 + BASE_COOLDOWN + 200)     # erneut gesperrt kurz nach Retry → doppelte Pause
    assert urls == [] and s3["cooldown"] == 2 * BASE_COOLDOWN
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        _selftest()
    else:
        sys.exit(main())
