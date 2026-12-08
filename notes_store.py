"""
SQLite-backed notes store: the agent's only persistent state.

Notes are scoped to a user_id, not a session, so a note saved in one
conversation can be recalled in a later one. That's what makes this tool
"stateful" in an interesting way: the right answer depends on what happened
in earlier traces, not just the current one.
"""

import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

DB_PATH = os.environ.get("NOTES_DB_PATH", os.path.join(os.path.dirname(__file__), "nimbus_notes.db"))

_SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
)
"""


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(_SCHEMA)
    return conn


def _row_to_dict(row: sqlite3.Row) -> dict:
    return {
        "note_id": row["id"],
        "title": row["title"],
        "body": row["body"],
        "tags": [t for t in row["tags"].split(",") if t],
        "created_at": row["created_at"],
    }


def save(user_id: str, session_id: str, title: str, body: str, tags: list[str] | None = None) -> dict:
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(_connect()) as conn, conn:
        cur = conn.execute(
            "INSERT INTO notes (user_id, session_id, title, body, tags, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, session_id, title, body, ",".join(tags or []), created_at),
        )
        row = conn.execute("SELECT * FROM notes WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_dict(row)


def list_notes(user_id: str, query: str | None = None, tag: str | None = None) -> list[dict]:
    sql = "SELECT * FROM notes WHERE user_id = ?"
    params: list = [user_id]
    if query:
        sql += " AND (title LIKE ? OR body LIKE ?)"
        params += [f"%{query}%", f"%{query}%"]
    if tag:
        sql += " AND (',' || tags || ',') LIKE ?"
        params.append(f"%,{tag},%")
    sql += " ORDER BY id"
    with closing(_connect()) as conn:
        return [_row_to_dict(r) for r in conn.execute(sql, params).fetchall()]


def delete(user_id: str, note_id: int) -> dict:
    with closing(_connect()) as conn, conn:
        row = conn.execute(
            "SELECT * FROM notes WHERE id = ? AND user_id = ?", (note_id, user_id)
        ).fetchone()
        if row is None:
            raise KeyError(f"no note with note_id {note_id} for this user")
        conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
    return _row_to_dict(row)


def reset() -> None:
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM notes")
