"""Session and conversation message management backed by local SQLite."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from memory.database import LocalDatabase


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class ConversationMessage:
    id: int
    session_id: str
    role: str
    content: str
    model_name: str | None
    created_at: str


@dataclass(frozen=True)
class SessionInfo:
    id: str
    title: str
    model_name: str | None
    created_at: str
    updated_at: str
    message_count: int = 0


class ConversationMemory:
    """Stores and retrieves local conversation sessions and message history."""

    def __init__(self, database: LocalDatabase, max_context_messages: int = 12) -> None:
        self._db = database
        self._max_context_messages = max(2, max_context_messages)
        self._db.connect()

    def create_session(
        self,
        title: str = "Local Session",
        model_name: str | None = None,
        session_id: str | None = None,
    ) -> SessionInfo:
        sid = session_id or uuid.uuid4().hex[:12]
        now = _utc_now_iso()
        self._db.execute(
            """
            INSERT INTO sessions (id, title, model_name, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (sid, title, model_name, now, now),
        )
        return SessionInfo(
            id=sid,
            title=title,
            model_name=model_name,
            created_at=now,
            updated_at=now,
            message_count=0,
        )

    def get_session(self, session_id: str) -> SessionInfo | None:
        row = self._db.fetchone(
            """
            SELECT s.id, s.title, s.model_name, s.created_at, s.updated_at,
                   COUNT(m.id) AS message_count
            FROM sessions s
            LEFT JOIN messages m ON m.session_id = s.id
            WHERE s.id = ?
            GROUP BY s.id
            """,
            (session_id,),
        )
        if row is None:
            return None
        return SessionInfo(
            id=row["id"],
            title=row["title"],
            model_name=row["model_name"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            message_count=int(row["message_count"]),
        )

    def list_sessions(self, limit: int = 10) -> list[SessionInfo]:
        rows = self._db.fetchall(
            """
            SELECT s.id, s.title, s.model_name, s.created_at, s.updated_at,
                   COUNT(m.id) AS message_count
            FROM sessions s
            LEFT JOIN messages m ON m.session_id = s.id
            GROUP BY s.id
            ORDER BY s.updated_at DESC
            LIMIT ?
            """,
            (limit,),
        )
        return [
            SessionInfo(
                id=row["id"],
                title=row["title"],
                model_name=row["model_name"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                message_count=int(row["message_count"]),
            )
            for row in rows
        ]

    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        model_name: str | None = None,
    ) -> ConversationMessage:
        now = _utc_now_iso()
        cursor = self._db.execute(
            """
            INSERT INTO messages (session_id, role, content, model_name, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (session_id, role, content, model_name, now),
        )
        self._db.execute(
            "UPDATE sessions SET updated_at = ?, model_name = COALESCE(?, model_name) WHERE id = ?",
            (now, model_name, session_id),
        )
        return ConversationMessage(
            id=int(cursor.lastrowid or 0),
            session_id=session_id,
            role=role,
            content=content,
            model_name=model_name,
            created_at=now,
        )

    def get_recent_messages(
        self,
        session_id: str,
        limit: int | None = None,
    ) -> list[ConversationMessage]:
        effective_limit = limit if limit is not None else self._max_context_messages
        rows = self._db.fetchall(
            """
            SELECT id, session_id, role, content, model_name, created_at
            FROM (
                SELECT id, session_id, role, content, model_name, created_at
                FROM messages
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
            )
            ORDER BY id ASC
            """,
            (session_id, effective_limit),
        )
        return [
            ConversationMessage(
                id=int(row["id"]),
                session_id=row["session_id"],
                role=row["role"],
                content=row["content"],
                model_name=row["model_name"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    def to_llm_messages(self, session_id: str, system_prompt: str) -> list[dict[str, Any]]:
        """Format recent conversation history for local LLM chat APIs."""
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for item in self.get_recent_messages(session_id):
            role = item.role if item.role in ("user", "assistant") else "user"
            messages.append({"role": role, "content": item.content})
        return messages

    def clear_session_messages(self, session_id: str) -> int:
        cursor = self._db.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        return cursor.rowcount
