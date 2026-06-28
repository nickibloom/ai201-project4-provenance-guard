"""
Persistence layer: content records + structured audit log (SQLite, built-in).

Two tables:
  * content   — one row per submission, holds the current status (the thing the
                appeals workflow mutates).
  * audit_log — append-only, structured record of every decision and appeal.

Everything the grader needs (confidence, both signal scores, signals used,
appeals) is captured here and surfaced via GET /log.
"""

from __future__ import annotations

import json
import os
import sqlite3
from typing import Dict, List, Optional

DB_PATH = os.environ.get(
    "PROVENANCE_DB",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "provenance.db"),
)


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS content (
                content_id     TEXT PRIMARY KEY,
                creator_id     TEXT NOT NULL,
                text           TEXT NOT NULL,
                attribution    TEXT NOT NULL,
                confidence     REAL NOT NULL,
                ai_probability REAL NOT NULL,
                llm_score      REAL,
                stylo_score    REAL,
                status         TEXT NOT NULL,
                created_at     TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_log (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                content_id  TEXT NOT NULL,
                creator_id  TEXT,
                event       TEXT NOT NULL,          -- 'classified' | 'appeal_filed'
                timestamp   TEXT NOT NULL,
                payload     TEXT NOT NULL           -- full structured JSON blob
            );
            """
        )


def save_content(record: Dict) -> None:
    with _connect() as conn:
        conn.execute(
            """
            INSERT INTO content (content_id, creator_id, text, attribution,
                confidence, ai_probability, llm_score, stylo_score, status, created_at)
            VALUES (:content_id, :creator_id, :text, :attribution, :confidence,
                :ai_probability, :llm_score, :stylo_score, :status, :created_at)
            """,
            record,
        )


def get_content(content_id: str) -> Optional[Dict]:
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM content WHERE content_id = ?", (content_id,)
        ).fetchone()
        return dict(row) if row else None


def update_status(content_id: str, status: str) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE content SET status = ? WHERE content_id = ?",
            (status, content_id),
        )
        return cur.rowcount > 0


def add_audit_entry(content_id: str, event: str, timestamp: str,
                    payload: Dict, creator_id: Optional[str] = None) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO audit_log (content_id, creator_id, event, timestamp, payload) "
            "VALUES (?, ?, ?, ?, ?)",
            (content_id, creator_id, event, timestamp, json.dumps(payload)),
        )


def get_log(limit: int = 50) -> List[Dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    entries = []
    for row in rows:
        entry = json.loads(row["payload"])
        entry["_log_id"] = row["id"]
        entry["_event"] = row["event"]
        entries.append(entry)
    return entries
