"""SQLite storage. One file and one lock are plenty for a personal WhatsApp account."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
  chat_id TEXT PRIMARY KEY, contact_name TEXT, access TEXT,
  mode TEXT DEFAULT 'OWNER',      -- OWNER | ASSISTANT | HOLD
  pending_since REAL,             -- first unanswered message of the contact
  due_at REAL,                    -- when the assistant takes over
  last_inbound_at REAL, last_owner_at REAL, until REAL, hold_until REAL,
  ask_at REAL, ask_by TEXT,       -- addressed by name (owner | contact) and not answered yet
  session_s REAL
);
CREATE TABLE IF NOT EXISTS messages (
  event_id TEXT PRIMARY KEY,      -- a message delivered twice is handled once
  chat_id TEXT NOT NULL, ts REAL NOT NULL,
  direction TEXT NOT NULL,        -- in | owner | assistant
  text TEXT                       -- erased after retention_days
);
CREATE INDEX IF NOT EXISTS ix_messages ON messages(chat_id, ts);
CREATE TABLE IF NOT EXISTS decisions (   -- audit log, never contains message text
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, chat_id TEXT, kind TEXT NOT NULL, detail TEXT
);
"""
FIELDS = ("contact_name", "access", "mode", "pending_since", "due_at", "last_inbound_at", "last_owner_at",
          "until", "hold_until", "ask_at", "ask_by", "session_s")


class DB:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.lock = threading.RLock()

    def _all(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def add_message(self, event_id: str, chat_id: str, ts: float, direction: str, text: str | None) -> bool:
        """True for a new message, False for a duplicate."""
        with self.lock:
            return self.conn.execute("INSERT OR IGNORE INTO messages VALUES (?,?,?,?,?)",
                                     (event_id, chat_id, ts, direction, text)).rowcount == 1

    def recent(self, chat_id: str, limit: int) -> list[dict]:
        return self._all("SELECT ts, direction, text FROM messages WHERE chat_id=? AND text IS NOT NULL "
                         "ORDER BY ts DESC LIMIT ?", (chat_id, limit))[::-1]

    def count_sent(self, since: float, chat_id: str | None = None) -> int:
        q, args = "SELECT COUNT(*) n FROM messages WHERE direction='assistant' AND ts>=?", [since]
        if chat_id:
            q, args = q + " AND chat_id=?", args + [chat_id]
        return self._all(q, args)[0]["n"]

    def get_conv(self, chat_id: str) -> dict | None:
        rows = self._all("SELECT * FROM conversations WHERE chat_id=?", (chat_id,))
        return rows[0] if rows else None

    def save_conv(self, c: dict) -> None:
        with self.lock:
            self.conn.execute(
                f"INSERT INTO conversations (chat_id, {', '.join(FIELDS)}) VALUES (?{', ?' * len(FIELDS)}) "
                f"ON CONFLICT(chat_id) DO UPDATE SET " + ", ".join(f"{f}=excluded.{f}" for f in FIELDS),
                (c["chat_id"], *[c.get(f) for f in FIELDS]))

    def due(self, now: float) -> list[dict]:
        return self._all("SELECT * FROM conversations WHERE due_at<=? AND mode='OWNER'", (now,))

    def open_asks(self, since: float) -> list[dict]:
        return self._all("SELECT * FROM conversations WHERE ask_at>=?", (since,))

    def log_decision(self, chat_id: str, kind: str, detail: str = "") -> None:
        with self.lock:
            self.conn.execute("INSERT INTO decisions (ts, chat_id, kind, detail) VALUES (?,?,?,?)",
                              (time.time(), chat_id, kind, detail))

    def report(self, since: float) -> dict:
        kinds = self._all("SELECT kind, COUNT(*) n FROM decisions WHERE ts>=? GROUP BY kind", (since,))
        return {"decisions": {r["kind"]: r["n"] for r in kinds},
                "last_message_at": self._all("SELECT MAX(ts) t FROM messages")[0]["t"]}

    def prune(self, days: float) -> None:
        with self.lock:
            self.conn.execute("UPDATE messages SET text=NULL WHERE ts<? AND text IS NOT NULL",
                              (time.time() - days * 86400,))
