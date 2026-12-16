"""SQLite storage: seen projects (each shown once), bid drafts, and where each project's card lives."""
from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import asdict
from pathlib import Path

from .freelancer import Project

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY,
    data TEXT NOT NULL,
    seen_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS drafts (
    project_id INTEGER PRIMARY KEY,
    amount REAL NOT NULL,
    period INTEGER NOT NULL,
    text TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',  -- draft | sent | cancelled
    bid_id INTEGER,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS marks (
    project_id INTEGER PRIMARY KEY,
    status TEXT NOT NULL DEFAULT '',     -- '' | bookmarked | rejected | bid
    message_id INTEGER,                  -- the project's card in Telegram; 0 = removed for good
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS events (     -- for statistics: what happened to which project and when
    ts INTEGER NOT NULL,
    project_id INTEGER NOT NULL,
    kind TEXT NOT NULL                   -- shown | talk | draft | bid | bookmarked | rejected
);
CREATE INDEX IF NOT EXISTS events_ts ON events (ts);
CREATE TABLE IF NOT EXISTS chats (      -- a Freelancer conversation <-> its Telegram tab
    thread_id INTEGER PRIMARY KEY,
    project_id INTEGER,
    client_name TEXT NOT NULL DEFAULT '',
    topic_id INTEGER,                    -- the "📨 …" tab; NULL = closed
    last_msg_id INTEGER NOT NULL DEFAULT 0,  -- the newest message already handled
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class Storage:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)

    # --- projects ---
    def unseen(self, projects: list[Project]) -> list[Project]:
        """Only the projects that are not in the database yet."""
        if not projects:
            return []
        ids = [p.id for p in projects]
        marks = ",".join("?" * len(ids))
        seen = {r[0] for r in self._db.execute(f"SELECT id FROM projects WHERE id IN ({marks})", ids)}
        return [p for p in projects if p.id not in seen]

    def mark_seen(self, projects: list[Project]) -> None:
        now = int(time.time())
        self._db.executemany(
            "INSERT OR IGNORE INTO projects (id, data, seen_at) VALUES (?, ?, ?)",
            [(p.id, json.dumps(asdict(p), ensure_ascii=False), now) for p in projects],
        )
        self._db.commit()

    def forget(self, ids: set[int]) -> None:
        """Make projects "unseen" again (their card could not be posted)."""
        self._db.executemany("DELETE FROM projects WHERE id = ?", [(i,) for i in ids])
        self._db.commit()

    def get_project(self, project_id: int) -> Project | None:
        row = self._db.execute("SELECT data FROM projects WHERE id = ?", (project_id,)).fetchone()
        return Project(**json.loads(row["data"])) if row else None

    # --- bid drafts ---
    def save_draft(self, project_id: int, amount: float, period: int, text: str, note: str = "") -> None:
        self._db.execute(
            """INSERT INTO drafts (project_id, amount, period, text, note, status, updated_at)
               VALUES (?, ?, ?, ?, ?, 'draft', ?)
               ON CONFLICT(project_id) DO UPDATE SET amount=excluded.amount, period=excluded.period,
                 text=excluded.text, note=excluded.note, status='draft', updated_at=excluded.updated_at""",
            (project_id, amount, period, text, note, int(time.time())),
        )
        self._db.commit()

    def get_draft(self, project_id: int) -> sqlite3.Row | None:
        return self._db.execute("SELECT * FROM drafts WHERE project_id = ?", (project_id,)).fetchone()

    def update_draft(self, project_id: int, **fields) -> None:
        # column names come only from our own code, values are passed as parameters
        cols = ", ".join(f"{k} = ?" for k in fields)
        self._db.execute(
            f"UPDATE drafts SET {cols}, updated_at = ? WHERE project_id = ?",
            [*fields.values(), int(time.time()), project_id],
        )
        self._db.commit()

    # --- conversations with clients ---
    def get_chat(self, thread_id: int) -> sqlite3.Row | None:
        return self._db.execute("SELECT * FROM chats WHERE thread_id = ?", (thread_id,)).fetchone()

    def chat_by_topic(self, topic_id: int) -> sqlite3.Row | None:
        return self._db.execute("SELECT * FROM chats WHERE topic_id = ?", (topic_id,)).fetchone()

    def save_chat(self, thread_id: int, **fields) -> None:
        """Creates the row if needed and updates the given fields (column names come only from our code)."""
        if self.get_chat(thread_id) is None:
            self._db.execute("INSERT INTO chats (thread_id, updated_at) VALUES (?, ?)", (thread_id, int(time.time())))
        if fields:
            cols = ", ".join(f"{k} = ?" for k in fields)
            self._db.execute(f"UPDATE chats SET {cols} WHERE thread_id = ?", [*fields.values(), thread_id])
        self._db.commit()

    def open_chats(self) -> list[sqlite3.Row]:
        return self._db.execute("SELECT * FROM chats WHERE topic_id IS NOT NULL").fetchall()

    # --- statistics ---
    def log_event(self, project_id: int, kind: str) -> None:
        self._db.execute(
            "INSERT INTO events (ts, project_id, kind) VALUES (?, ?, ?)", (int(time.time()), project_id, kind)
        )
        self._db.commit()

    def event_counts(self, since: int) -> dict[str, int]:
        """How many different projects had each event since `since`; 'touched' = any action at all."""
        rows = self._db.execute(
            "SELECT kind, COUNT(DISTINCT project_id) n FROM events WHERE ts >= ? GROUP BY kind", (since,)
        ).fetchall()
        counts = {r["kind"]: r["n"] for r in rows}
        counts["touched"] = self._db.execute(
            "SELECT COUNT(DISTINCT project_id) FROM events WHERE ts >= ? AND kind != 'shown'", (since,)
        ).fetchone()[0]
        return counts

    # --- cards: status and Telegram message ---
    def set_message(self, project_id: int, message_id: int) -> None:
        self._db.execute(
            """INSERT INTO marks (project_id, message_id, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(project_id) DO UPDATE SET message_id=excluded.message_id""",
            (project_id, message_id, int(time.time())),
        )
        self._db.commit()

    def set_status(self, project_id: int, status: str) -> None:
        self._db.execute(
            """INSERT INTO marks (project_id, status, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(project_id) DO UPDATE SET status=excluded.status, updated_at=excluded.updated_at""",
            (project_id, status, int(time.time())),
        )
        self._db.commit()

    def get_message_id(self, project_id: int) -> int | None:
        row = self._db.execute("SELECT message_id FROM marks WHERE project_id = ?", (project_id,)).fetchone()
        return row["message_id"] if row else None

    def get_status(self, project_id: int) -> str:
        row = self._db.execute("SELECT status FROM marks WHERE project_id = ?", (project_id,)).fetchone()
        return row["status"] if row else ""

    def projects_by_status(self, status: str, limit: int) -> list[tuple[Project, str, int]]:
        """Projects with a card: new | bookmarked | rejected | bid | all, newest first."""
        where = {"all": "", "new": "AND m.status = ''"}.get(status, "AND m.status = ?")
        args = [] if status in ("all", "new") else [status]
        rows = self._db.execute(
            f"""SELECT p.data, m.status, m.updated_at FROM marks m JOIN projects p ON p.id = m.project_id
               WHERE m.message_id IS NOT NULL {where} ORDER BY m.updated_at DESC LIMIT ?""",
            [*args, limit],
        ).fetchall()
        return [(Project(**json.loads(r["data"])), r["status"], r["updated_at"]) for r in rows]

    def count_by_status(self) -> dict[str, int]:
        rows = self._db.execute(
            "SELECT status, COUNT(*) n FROM marks WHERE message_id IS NOT NULL GROUP BY status"
        ).fetchall()
        return {(r["status"] or "new"): r["n"] for r in rows}

    def rejected_cards(self) -> list[tuple[int, int, int]]:
        """Cards in the rejected tab: (project_id, message_id, when rejected)."""
        rows = self._db.execute(
            "SELECT project_id, message_id, updated_at FROM marks WHERE status = 'rejected' AND message_id > 0"
        ).fetchall()
        return [(r["project_id"], r["message_id"], r["updated_at"]) for r in rows]

    def drop_card(self, project_id: int) -> None:
        """The card was removed from Telegram for good (0, not NULL: the project must never come back)."""
        self._db.execute("UPDATE marks SET message_id = 0 WHERE project_id = ?", (project_id,))
        self._db.commit()

    # --- key/value service data ---
    def get_meta(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self._db.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self._db.commit()
