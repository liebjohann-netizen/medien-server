import os
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Dict, List, Optional

DB_PATH = os.environ.get("DB_PATH", "/data/book_swipe.db")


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
                book_id TEXT PRIMARY KEY,
                title TEXT,
                author TEXT,
                artwork TEXT,
                language TEXT,
                action TEXT NOT NULL,
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS downloaded_books (
                book_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                author TEXT DEFAULT '',
                artwork TEXT DEFAULT '',
                language TEXT DEFAULT 'en',
                source_url TEXT DEFAULT '',
                folder_rel TEXT NOT NULL,
                file_rel TEXT NOT NULL,
                size_bytes INTEGER DEFAULT 0,
                downloaded_at REAL NOT NULL
            );
            """
        )


def record_swipe(
    book_id: str,
    action: str,
    title: str = "",
    author: str = "",
    artwork: str = "",
    language: str = "en",
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO swipes (book_id, title, author, artwork, language, action, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(book_id) DO UPDATE SET
                action=excluded.action,
                title=excluded.title,
                author=excluded.author,
                artwork=excluded.artwork,
                language=excluded.language,
                created_at=excluded.created_at
            """,
            (book_id, title, author, artwork, language, action, time.time()),
        )


def delete_swipe(book_id: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM swipes WHERE book_id = ?", (book_id,))


def clear_left_swipes() -> int:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM swipes WHERE action = 'left'")
        return cur.rowcount


def get_swiped_ids() -> Dict[str, str]:
    with get_conn() as conn:
        rows = conn.execute("SELECT book_id, action FROM swipes").fetchall()
    return {r["book_id"]: r["action"] for r in rows}


def get_last_left_swipe() -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM swipes WHERE action = 'left' ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
    return dict(row) if row else None


def save_downloaded_book(
    book_id: str,
    title: str,
    author: str,
    artwork: str,
    language: str,
    source_url: str,
    folder_rel: str,
    file_rel: str,
    size_bytes: int,
) -> Dict[str, Any]:
    now = time.time()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO downloaded_books
                (book_id, title, author, artwork, language, source_url, folder_rel, file_rel, size_bytes, downloaded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(book_id) DO UPDATE SET
                size_bytes=excluded.size_bytes,
                downloaded_at=excluded.downloaded_at
            """,
            (book_id, title, author, artwork, language, source_url, folder_rel, file_rel, size_bytes, now),
        )
        row = conn.execute(
            "SELECT * FROM downloaded_books WHERE book_id = ?", (book_id,)
        ).fetchone()
    return dict(row)


def list_downloaded_books() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM downloaded_books ORDER BY downloaded_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_downloaded_book(book_id: str) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM downloaded_books WHERE book_id = ?", (book_id,)
        ).fetchone()
    return dict(row) if row else None


def remove_downloaded_book(book_id: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM downloaded_books WHERE book_id = ?", (book_id,))
