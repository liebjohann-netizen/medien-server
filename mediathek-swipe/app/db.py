import os
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

DB_PATH = os.environ.get("DB_PATH", "/data/mediathek_swipe.db")


@contextmanager
def get_conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS swipes (
                item_id TEXT PRIMARY KEY,
                title TEXT,
                channel TEXT,
                topic TEXT,
                action TEXT NOT NULL,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS downloads (
                item_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                channel TEXT DEFAULT '',
                topic TEXT DEFAULT '',
                duration INTEGER DEFAULT 0,
                website_url TEXT DEFAULT '',
                video_url TEXT DEFAULT '',
                thumb_url TEXT DEFAULT '',
                file_rel TEXT DEFAULT '',
                size_bytes INTEGER DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'queued',
                error TEXT DEFAULT '',
                created_at REAL NOT NULL,
                completed_at REAL DEFAULT 0
            );
            """
        )


def record_swipe(
    item_id: str,
    action: str,
    title: str = "",
    channel: str = "",
    topic: str = "",
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO swipes (item_id, title, channel, topic, action, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(item_id) DO UPDATE SET
                action=excluded.action,
                title=excluded.title,
                channel=excluded.channel,
                topic=excluded.topic,
                created_at=excluded.created_at
            """,
            (item_id, title, channel, topic, action, time.time()),
        )


def delete_swipe(item_id: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM swipes WHERE item_id = ?", (item_id,))


def clear_left_swipes() -> int:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM swipes WHERE action = 'left'")
        return cur.rowcount


def get_swiped_ids() -> Dict[str, str]:
    with get_conn() as conn:
        rows = conn.execute("SELECT item_id, action FROM swipes").fetchall()
    return {r["item_id"]: r["action"] for r in rows}


def get_last_left_swipe() -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM swipes WHERE action = 'left' ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
    return dict(row) if row else None


def upsert_download(
    item_id: str,
    title: str,
    channel: str,
    topic: str,
    duration: int,
    website_url: str,
    video_url: str,
    thumb_url: str = "",
    status: str = "queued",
) -> Dict[str, Any]:
    now = time.time()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO downloads
                (item_id, title, channel, topic, duration, website_url, video_url, thumb_url, status, error, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?)
            ON CONFLICT(item_id) DO UPDATE SET
                title=excluded.title,
                channel=excluded.channel,
                topic=excluded.topic,
                duration=excluded.duration,
                website_url=excluded.website_url,
                video_url=excluded.video_url,
                thumb_url=excluded.thumb_url,
                status=excluded.status,
                error='',
                created_at=excluded.created_at
            """,
            (item_id, title, channel, topic, duration, website_url, video_url, thumb_url, status, now),
        )
        row = conn.execute("SELECT * FROM downloads WHERE item_id = ?", (item_id,)).fetchone()
    return dict(row)


def update_download_status(
    item_id: str,
    status: str,
    file_rel: Optional[str] = None,
    size_bytes: Optional[int] = None,
    error: str = "",
    thumb_url: Optional[str] = None,
) -> None:
    with get_conn() as conn:
        completed = time.time() if status == "done" else 0.0
        sets = ["status = ?", "error = ?"]
        params: List[Any] = [status, error]
        if file_rel is not None:
            sets.append("file_rel = ?")
            params.append(file_rel)
        if size_bytes is not None:
            sets.append("size_bytes = ?")
            params.append(size_bytes)
        if thumb_url is not None:
            sets.append("thumb_url = ?")
            params.append(thumb_url)
        if status == "done":
            sets.append("completed_at = ?")
            params.append(completed)
        params.append(item_id)
        conn.execute(f"UPDATE downloads SET {', '.join(sets)} WHERE item_id = ?", params)


def list_downloads() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM downloads ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]


def get_download(item_id: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM downloads WHERE item_id = ?", (item_id,)).fetchone()
    return dict(row) if row else None


def delete_download(item_id: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM downloads WHERE item_id = ?", (item_id,))
