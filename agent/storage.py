"""SQLite storage: seen projects (each shown once), bid drafts and which message belongs to which project."""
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
