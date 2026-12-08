import os
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

DB_PATH = os.environ.get("DB_PATH", "/data/audio_swipe.db")

DEFAULT_SETTINGS: Dict[str, str] = {
    "default_auto_next": "1",
    "default_keep_ahead": "2",
    "worker_interval_minutes": os.environ.get("WORKER_INTERVAL_MINUTES", "10"),
}


@contextmanager
def get_conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _ensure_column(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS swipes (
                feed_url TEXT PRIMARY KEY,
                title TEXT,
                author TEXT,
                artwork TEXT,
                language TEXT,
                category TEXT,
                source TEXT,
                action TEXT NOT NULL,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tracked_feeds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                feed_url TEXT UNIQUE NOT NULL,
                folder_rel TEXT DEFAULT '',
                title TEXT NOT NULL,
                author TEXT DEFAULT '',
                artwork TEXT DEFAULT '',
                language TEXT DEFAULT 'de',
                category TEXT DEFAULT 'podcast',
                mode TEXT NOT NULL DEFAULT 'series',
                auto_next INTEGER NOT NULL DEFAULT 1,
                keep_ahead INTEGER NOT NULL DEFAULT 2,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS episode_history (
                feed_url TEXT NOT NULL,
                episode_key TEXT NOT NULL,
                title TEXT DEFAULT '',
                file_name TEXT DEFAULT '',
                size_bytes INTEGER DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'downloaded',
                downloaded_at REAL,
                deleted_at REAL,
                PRIMARY KEY (feed_url, episode_key)
            );

            CREATE TABLE IF NOT EXISTS activity_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                level TEXT NOT NULL DEFAULT 'info',
                action TEXT NOT NULL,
                feed_title TEXT DEFAULT '',
                episode_title TEXT DEFAULT '',
                message TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            """
        )
        # Safe migrations for pre-existing DBs
        _ensure_column(conn, "tracked_feeds", "folder_rel", "TEXT DEFAULT ''")
        _ensure_column(conn, "episode_history", "file_name", "TEXT DEFAULT ''")
        _ensure_column(conn, "episode_history", "size_bytes", "INTEGER DEFAULT 0")

        for k, v in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v)
            )


def get_settings() -> Dict[str, str]:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    data = dict(DEFAULT_SETTINGS)
    for r in rows:
        if r["key"] in DEFAULT_SETTINGS:
            data[r["key"]] = r["value"]
    return data


def update_settings(updates: Dict[str, Any]) -> Dict[str, str]:
    with get_conn() as conn:
        for k, v in updates.items():
            if v is None or k not in DEFAULT_SETTINGS:
                continue
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (k, str(v)),
            )
    return get_settings()


def record_swipe(
    feed_url: str,
    action: str,
    title: str = "",
    author: str = "",
    artwork: str = "",
    language: str = "",
    category: str = "",
    source: str = "",
) -> None:
    now = time.time()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO swipes (feed_url, title, author, artwork, language, category, source, action, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(feed_url) DO UPDATE SET
                action=excluded.action,
                title=excluded.title,
                author=excluded.author,
                artwork=excluded.artwork,
                language=excluded.language,
                category=excluded.category,
                source=excluded.source,
                created_at=excluded.created_at
            """,
            (feed_url, title, author, artwork, language, category, source, action, now),
        )


def delete_swipe(feed_url: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM swipes WHERE feed_url = ?", (feed_url,))


def clear_left_swipes() -> int:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM swipes WHERE action = 'left'")
        return cur.rowcount


def get_swiped_urls() -> Dict[str, str]:
    with get_conn() as conn:
        rows = conn.execute("SELECT feed_url, action FROM swipes").fetchall()
    return {r["feed_url"]: r["action"] for r in rows}


def get_last_swipe() -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM swipes ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
    return dict(row) if row else None


def upsert_tracked_feed(
    feed_url: str,
    title: str,
    folder_rel: str = "",
    author: str = "",
    artwork: str = "",
    language: str = "de",
    category: str = "podcast",
    mode: str = "series",
    auto_next: int = 1,
    keep_ahead: int = 2,
) -> Dict[str, Any]:
    now = time.time()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO tracked_feeds
                (feed_url, folder_rel, title, author, artwork, language, category, mode, auto_next, keep_ahead, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(feed_url) DO UPDATE SET
                folder_rel=CASE WHEN excluded.folder_rel != '' THEN excluded.folder_rel ELSE tracked_feeds.folder_rel END,
                title=CASE WHEN excluded.title != '' THEN excluded.title ELSE tracked_feeds.title END,
                author=CASE WHEN excluded.author != '' THEN excluded.author ELSE tracked_feeds.author END,
                artwork=CASE WHEN excluded.artwork != '' THEN excluded.artwork ELSE tracked_feeds.artwork END,
                category=CASE WHEN excluded.category != '' THEN excluded.category ELSE tracked_feeds.category END,
                mode=excluded.mode,
                auto_next=excluded.auto_next,
                keep_ahead=excluded.keep_ahead,
                updated_at=excluded.updated_at
            """,
            (
                feed_url,
                folder_rel,
                title,
                author,
                artwork,
                language,
                category,
                mode,
                auto_next,
                keep_ahead,
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM tracked_feeds WHERE feed_url = ?", (feed_url,)
        ).fetchone()
    return dict(row)


def list_tracked_feeds() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM tracked_feeds ORDER BY updated_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_tracked_feed(feed_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM tracked_feeds WHERE id = ?", (feed_id,)
        ).fetchone()
    return dict(row) if row else None


def get_tracked_feed_by_url(feed_url: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM tracked_feeds WHERE feed_url = ?", (feed_url,)
        ).fetchone()
    return dict(row) if row else None


def update_tracked_feed(feed_id: int, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    allowed = {"mode", "auto_next", "keep_ahead", "folder_rel", "title", "artwork", "category"}
    sets = []
    params: List[Any] = []
    for k, v in fields.items():
        if k in allowed:
            sets.append(f"{k} = ?")
            params.append(v)
    if not sets:
        return get_tracked_feed(feed_id)
    sets.append("updated_at = ?")
    params.append(time.time())
    params.append(feed_id)
    with get_conn() as conn:
        conn.execute(f"UPDATE tracked_feeds SET {', '.join(sets)} WHERE id = ?", params)
        row = conn.execute(
            "SELECT * FROM tracked_feeds WHERE id = ?", (feed_id,)
        ).fetchone()
    return dict(row) if row else None


def delete_tracked_feed(feed_id: int) -> None:
    with get_conn() as conn:
        row = conn.execute("SELECT feed_url FROM tracked_feeds WHERE id = ?", (feed_id,)).fetchone()
        if row:
            conn.execute("DELETE FROM episode_history WHERE feed_url = ?", (row["feed_url"],))
        conn.execute("DELETE FROM tracked_feeds WHERE id = ?", (feed_id,))


def mark_episode_history(
    feed_url: str,
    episode_key: str,
    title: str = "",
    status: str = "downloaded",
    file_name: Optional[str] = None,
    size_bytes: Optional[int] = None,
    deleted_at: Optional[float] = None,
) -> None:
    now = time.time()
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT * FROM episode_history WHERE feed_url = ? AND episode_key = ?",
            (feed_url, episode_key),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE episode_history SET
                    title = CASE WHEN ? != '' THEN ? ELSE title END,
                    file_name = CASE WHEN ? IS NOT NULL AND ? != '' THEN ? ELSE file_name END,
                    size_bytes = CASE WHEN ? IS NOT NULL AND ? > 0 THEN ? ELSE size_bytes END,
                    status = ?,
                    deleted_at = COALESCE(?, deleted_at)
                WHERE feed_url = ? AND episode_key = ?
                """,
                (
                    title,
                    title,
                    file_name,
                    file_name,
                    file_name,
                    size_bytes,
                    size_bytes,
                    size_bytes,
                    status,
                    deleted_at,
                    feed_url,
                    episode_key,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO episode_history
                    (feed_url, episode_key, title, file_name, size_bytes, status, downloaded_at, deleted_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    feed_url,
                    episode_key,
                    title,
                    file_name or "",
                    size_bytes or 0,
                    status,
                    now,
                    deleted_at,
                ),
            )


def delete_episode_history_entry(feed_url: str, episode_key: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "DELETE FROM episode_history WHERE feed_url = ? AND episode_key = ?",
            (feed_url, episode_key),
        )


def get_episode_history(feed_url: str) -> Dict[str, Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM episode_history WHERE feed_url = ?", (feed_url,)
        ).fetchall()
    return {r["episode_key"]: dict(r) for r in rows}


def recent_downloads(days: int = 30) -> List[Dict[str, Any]]:
    """Fertige Folgen der letzten Tage, für die Download-Statistik im Cockpit."""
    since = time.time() - days * 86400
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT feed_url, episode_key, title, size_bytes, downloaded_at FROM episode_history "
            "WHERE downloaded_at >= ? ORDER BY downloaded_at",
            (since,),
        ).fetchall()
    return [dict(r) for r in rows]


def log_activity(
    action: str,
    message: str,
    feed_title: str = "",
    episode_title: str = "",
    level: str = "info",
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO activity_log (level, action, feed_title, episode_title, message, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (level, action, feed_title, episode_title, message, time.time()),
        )
        conn.execute(
            "DELETE FROM activity_log WHERE id NOT IN "
            "(SELECT id FROM activity_log ORDER BY id DESC LIMIT 300)"
        )


def list_activity(limit: int = 80) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM activity_log ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]
