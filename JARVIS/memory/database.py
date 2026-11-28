"""Local SQLite database manager for Jarvis conversational memory and FTS5 retrieval."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any


class LocalDatabase:
    """Manages the local SQLite database inside the Jarvis data directory.

    Supports:
    - Ordered multi-conversation sessions and messages
    - Optional SQLite FTS5 full-text search index (with automatic LIKE fallback)
    - Structured user preference / fact storage
    - Per-session active task context (last query, tool output, discussed entities)
    """

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection | None = None
        self.fts5_enabled: bool = False

    def connect(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._initialize_schema()
        return self._conn

    def _initialize_schema(self) -> None:
        assert self._conn is not None
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    model_name TEXT,
                    summary TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._ensure_column("sessions", "summary", "TEXT DEFAULT ''")

            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('system', 'user', 'assistant', 'tool')),
                    content TEXT NOT NULL,
                    model_name TEXT,
                    metadata_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                )
                """
            )
            self._ensure_column("messages", "metadata_json", "TEXT DEFAULT '{}'")

            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_messages_session_time
                ON messages(session_id, id)
                """
            )

            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fact_key TEXT NOT NULL UNIQUE,
                    fact_value TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'preference',
                    source_session_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS task_context (
                    session_id TEXT PRIMARY KEY,
                    last_user_query TEXT DEFAULT '',
                    last_topic TEXT DEFAULT '',
                    last_tool_name TEXT DEFAULT '',
                    last_tool_args_json TEXT DEFAULT '{}',
                    last_tool_result_json TEXT DEFAULT '{}',
                    discussed_entities_json TEXT DEFAULT '{}',
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
                )
                """
            )

            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS granted_permissions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tool_name TEXT NOT NULL,
                    scope_key TEXT NOT NULL,
                    scope_label TEXT NOT NULL,
                    risk_level TEXT NOT NULL CHECK(risk_level IN ('low', 'medium')),
                    arguments_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    expires_at TEXT,
                    last_used_at TEXT,
                    revoked_at TEXT,
                    UNIQUE(tool_name, scope_key)
                )
                """
            )

            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_granted_permissions_lookup
                ON granted_permissions(tool_name, scope_key, revoked_at)
                """
            )

            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS permission_audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    scope_key TEXT DEFAULT '',
                    risk_level TEXT DEFAULT '',
                    pending_action_id TEXT DEFAULT '',
                    detail TEXT DEFAULT ''
                )
                """
            )

        self._initialize_fts5()

    def _ensure_column(self, table: str, column: str, definition: str) -> None:
        """Safely migrate existing Phase 1 SQLite databases in-place."""
        assert self._conn is not None
        cols = {
            row["name"]
            for row in self._conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in cols:
            self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def _initialize_fts5(self) -> None:
        assert self._conn is not None
        try:
            with self._conn:
                self._conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                        content,
                        session_id UNINDEXED,
                        role UNINDEXED,
                        content='messages',
                        content_rowid='id'
                    )
                    """
                )
                self._conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
                        INSERT INTO messages_fts(rowid, content, session_id, role)
                        VALUES (new.id, new.content, new.session_id, new.role);
                    END
                    """
                )
                self._conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
                        INSERT INTO messages_fts(messages_fts, rowid, content, session_id, role)
                        VALUES ('delete', old.id, old.content, old.session_id, old.role);
                    END
                    """
                )
                self._conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
                        INSERT INTO messages_fts(messages_fts, rowid, content, session_id, role)
                        VALUES ('delete', old.id, old.content, old.session_id, old.role);
                        INSERT INTO messages_fts(rowid, content, session_id, role)
                        VALUES (new.id, new.content, new.session_id, new.role);
                    END
                    """
                )
                # Ensure any pre-existing Phase 1 rows are indexed in FTS5
                msg_count = self._conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
                fts_count = self._conn.execute("SELECT COUNT(*) FROM messages_fts").fetchone()[0]
                if msg_count > 0 and fts_count == 0:
                    self._conn.execute(
                        "INSERT INTO messages_fts(messages_fts) VALUES('rebuild')"
                    )
            self.fts5_enabled = True
        except sqlite3.OperationalError:
            self.fts5_enabled = False

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        conn = self.connect()
        with conn:
            return conn.execute(sql, params)

    def fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        conn = self.connect()
        cursor = conn.execute(sql, params)
        return list(cursor.fetchall())

    def fetchone(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        conn = self.connect()
        cursor = conn.execute(sql, params)
        return cursor.fetchone()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None
