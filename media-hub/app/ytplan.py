"""YouTube-Tagesplan: feste Download-Zeitpunkte statt Zufallspausen.

Pro Tag ein im Voraus berechenbarer Plan (gleiches Datum → gleicher Plan): ungefähr alle
4 Std. ein Startzeitpunkt mit zufälliger Uhrzeit, nur im Wachfenster (nachts nichts), je
2–5 Videos, meist 3. Neue Videos warten in MeTube als „pending“ und werden erst zum Slot
gestartet. tick() ist reine Logik, main.py führt die Aktionen gegen MeTube aus.
"""

import datetime as dt
import os
import random
import re

_hm = lambda s: int(s[:2]) * 60 + int(s[3:5])  # noqa: E731  "08:30" → 510
# Wachfenster für Slots (Kalibrier-Knopf: an den eigenen Schlaf anpassen)
WAKE_START, WAKE_END = (_hm(x) for x in os.environ.get("YT_WAKE", "08:30-22:30").split("-"))
COUNTS, WEIGHTS = (2, 3, 4, 5), (25, 45, 20, 10)  # meist 3, Ø ≈ 3,2
GAP_MIN, GAP_MAX = 200, 280                       # Minuten zwischen Slots: ~4 Std. ± 40 Min.
GRACE = 2 * 3600                                  # verpasster Slot (Laptop schlief) gilt 2 Std. nach
DRIP_MIN, DRIP_MAX = 60, 180                      # Warteliste → MeTube-pending: 1 Video alle 1–3 Min., tagsüber
BLOCK_MARKERS = ("HTTP Error 429", "Too Many Requests", "confirm you", "not a bot", "rate-limited")
NET_MARKERS = ("Network is unreachable", "Connection reset by peer", "Connection aborted",
               "Failed to establish a new connection", "Temporary failure in name resolution", "timed out")
_ID_RE = re.compile(r"(?:[?&]v=|youtu\.be/|shorts/|embed/|live/)([A-Za-z0-9_-]{11})")
# Felder, mit denen ein Eintrag 1:1 neu bei MeTube angelegt werden kann
ADD_FIELDS = ("url", "download_type", "quality", "codec", "format", "folder", "custom_name_prefix",
              "audio_tags", "subtitle_language", "subtitle_mode", "ytdl_options_presets", "split_by_chapters",
              "sponsorblock", "chapter_template", "playlist_item_limit")


def yt_id(item: dict) -> str:
    m = _ID_RE.search(str(item.get("url") or ""))
    return m.group(1) if m else ""


def day_slots(day: dt.date) -> list[tuple[float, int]]:
    """(Startzeit, Anzahl Videos) für einen Tag. Deterministisch: aus dem Datum geseedet."""
    rng = random.Random(f"yt-plan:{day.isoformat()}")
    midnight = dt.datetime.combine(day, dt.time())
    out, t = [], WAKE_START + rng.randint(0, 90)
    while t <= WAKE_END:
        out.append(((midnight + dt.timedelta(minutes=t)).timestamp(), rng.choices(COUNTS, WEIGHTS)[0]))
        t += rng.randint(GAP_MIN, GAP_MAX)
    return out


def upcoming(now: float, days: int = 2) -> list[tuple[float, int]]:
    today = dt.date.fromtimestamp(now)
    return [s for i in range(days + 1) for s in day_slots(today + dt.timedelta(days=i)) if s[0] > now]


def add_body(item: dict) -> dict:
    """MeTube-/add-Body aus einem Verlaufseintrag (Titel nur für die Anzeige)."""
    body = {k: item[k] for k in ADD_FIELDS if item.get(k) not in (None, "")}
    body["title"] = item.get("title") or body.get("url", "")
    return body


def waiting(history: dict, state: dict, known_ids: set[str]) -> list[dict]:
    """Alles, was auf einen Slot wartet, in Startreihenfolge: MeTube-pending (das sieht man im
    Companion), dann die eigene Warteliste. Die tröpfelt von vorn nach pending, Reihenfolge bleibt."""
    items = (history.get("pending") or []) + (state.get("backlog") or [])
    return [x for x in items if yt_id(x) not in known_ids]


def tick(history: dict, state: dict, now: float, known_ids: set[str]) -> tuple[dict, dict]:
    """Ein Durchlauf. Gibt (neuer Zustand, Aktionen) zurück.

    Aktionen: undone = Fehler-URLs, die aus MeTubes Verlauf raus (stehen dann in state["backlog"],
    ohne erneute YouTube-Abfrage); drop = pending-URLs, die schon geladen/geschaut
    sind; start = pending-URLs, die jetzt laden; add = Bodies aus der Warteliste, die jetzt laden.
    Den Zustand VOR den Aktionen speichern, sonst gehen geparkte Videos verloren.
    """
    state = dict(state)
    pending, done = (history.get(k) or [] for k in ("pending", "done"))
    backlog = list(state.get("backlog") or [])
    have = {x.get("url") for x in backlog} | {x.get("url") for x in pending}
    act = {"undone": [], "drop": [], "start": [], "add": [], "drip": None}

    def park(x: dict) -> None:
        if x["url"] not in have and yt_id(x) not in known_ids:
            have.add(x["url"])
            backlog.append(add_body(x))

    # Was direkt in MeTubes Warteschlange steht (Companion „Jetzt laden“), lädt sofort: bewusst so.
    # 1) Sperre (429) oder Netzwerkfehler → Warteliste, ein späterer Slot lädt sie erneut
    for x in done:
        if x.get("status") != "error" or not x.get("url"):
            continue
        text = f"{x.get('msg') or ''} {x.get('error') or ''}"
        block = any(m in text for m in BLOCK_MARKERS)
        if block or any(m in text for m in NET_MARKERS):
            act["undone"].append(x["url"])
            park(x)
            if block:
                state["block_at"] = now

    # 2) Schon geladen oder geschaut → nie wieder laden
    act["drop"] = [x["url"] for x in pending if yt_id(x) in known_ids]
    backlog = [x for x in backlog if yt_id(x) not in known_ids]
    state["backlog"] = backlog

    # 3) Fälliger Slot? Verpasste (Laptop schlief > 2 Std.) werden ausgelassen, nicht nachgeholt.
    due = [s for s in day_slots(dt.date.fromtimestamp(now)) if state.get("last_slot", 0) < s[0] <= now]
    if due:
        at, n = due[-1]
        state["last_slot"] = at
        entry = {"at": at, "n": n, "started": 0}
        if now - at > GRACE:
            entry["skipped"] = "verpasst"
        elif state.get("block_at", 0) > at - 4 * 3600:
            entry["skipped"] = "YouTube-Sperre, Pause"
        else:
            batch = waiting(history, state, known_ids)[:n]
            act["add"] = [dict(x, auto_start=True) for x in batch if "status" not in x]
            act["start"] = [x["url"] for x in batch if "status" in x]
            state["backlog"] = [x for x in backlog if x not in batch]
            entry["started"] = len(batch)
            entry["titles"] = [x.get("title") or x["url"] for x in batch]
        state["log"] = ((state.get("log") or []) + [entry])[-40:]
    # 4) Warteliste nach und nach als „pending“ in MeTube anlegen, damit der Companion alles zeigt.
    #    Jedes Anlegen fragt YouTube einmal ab → langsam und nur im Wachfenster.
    minute = dt.datetime.fromtimestamp(now).hour * 60 + dt.datetime.fromtimestamp(now).minute
    if (state["backlog"] and not act["add"] and WAKE_START <= minute <= WAKE_END
            and now >= state.get("next_drip", 0)):
        act["drip"] = dict(state["backlog"][0], auto_start=False)
        state["next_drip"] = now + random.randint(DRIP_MIN, DRIP_MAX)
    state.pop("started", None)
    return state, act


def _selftest() -> None:
    day = dt.date(2026, 12, 8)
    slots = day_slots(day)
    assert slots == day_slots(day), "gleicher Tag → gleicher Plan"
    hours = [dt.datetime.fromtimestamp(t).hour + dt.datetime.fromtimestamp(t).minute / 60 for t, _ in slots]
    assert 3 <= len(slots) <= 5 and all(8.5 <= h <= 22.5 for h in hours), hours
    assert all(n in COUNTS for _, n in slots)
    many = [n for i in range(400) for _, n in day_slots(day + dt.timedelta(days=i))]
    assert max(set(many), key=many.count) == 3 and 2.9 < sum(many) / len(many) < 3.5

    url = lambda v: f"https://www.youtube.com/watch?v={v}"  # noqa: E731
    item = lambda v, **k: {"url": url(v), "title": v, "download_type": "video", "quality": "best", "folder": "Dokus", **k}  # noqa: E731
    at, n = slots[0]
    h = {"queue": [item("QQQQQQQQQQQ", status="queued")],
         "pending": [item(c * 11, status="pending") for c in "ABCDEFG"] + [item("WWWWWWWWWWW", status="pending")],
         "done": [item("XXXXXXXXXXX", status="error", msg="HTTP Error 429: Too Many Requests"),
                  item("YYYYYYYYYYY", status="error", msg="Video unavailable")]}
    # vor dem ersten Slot: nichts starten, aber parken/aufräumen; direkt Gestartetes bleibt
    s, a = tick(h, {"backlog": [add_body(item("QQQQQQQQQQQ"))]}, at - 60, {"WWWWWWWWWWW"})
    assert a["start"] == a["add"] == [] and a["drop"] == [url("WWWWWWWWWWW")]
    assert a["undone"] == [url("XXXXXXXXXXX")]
    assert [b["url"] for b in s["backlog"]] == [url("QQQQQQQQQQQ"), url("XXXXXXXXXXX")]
    assert s["backlog"][0]["folder"] == "Dokus" and "status" not in s["backlog"][0]
    # Slot fällig, aber gerade gesperrt → Pause
    h2 = {"pending": h["pending"]}
    s, a = tick(h2, s, at + 30, set())
    assert a["start"] == a["add"] == [] and s["log"][-1]["skipped"]
    # nächster Slot ohne Sperre → genau n, Warteliste zuerst, geschaute nicht
    at2, n2 = slots[1]
    s["block_at"] = 0
    s, a = tick(h2, s, at2 + 30, {"XXXXXXXXXXX", "AAAAAAAAAAA"})
    order = [url(c * 11) for c in "BCDEFG"] + [url("QQQQQQQQQQQ")]
    assert a["start"] + [b["url"] for b in a["add"]] == order[:n2], (a, n2)
    assert all(b["auto_start"] is True and "title" in b for b in a["add"])
    # Warteliste tröpfelt tagsüber nach MeTube (pending), nachts nicht
    noon = dt.datetime.combine(day, dt.time(12, 1)).timestamp()
    _, a = tick({}, {"backlog": [add_body(item("ZZZZZZZZZZZ"))], "last_slot": noon}, noon, set())
    assert a["drip"]["url"] == url("ZZZZZZZZZZZ") and a["drip"]["auto_start"] is False
    night = dt.datetime.combine(day, dt.time(3, 0)).timestamp()
    assert tick({}, {"backlog": [add_body(item("ZZZZZZZZZZZ"))]}, night, set())[1]["drip"] is None
    # gleicher Slot nicht doppelt
    s, a = tick({"pending": []}, s, at2 + 90, set())
    assert a["start"] == a["add"] == []
    # Laptop schlief über den Slot hinaus → auslassen statt nachholen
    at3, _ = slots[2]
    s, a = tick(h2, s, at3 + GRACE + 60, set())
    assert a["start"] == [] and s["log"][-1]["skipped"] == "verpasst"
    print("ytplan selftest ok")


if __name__ == "__main__":
    _selftest()
