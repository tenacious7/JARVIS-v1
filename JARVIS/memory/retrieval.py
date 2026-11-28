"""Expandable local memory retrieval interface.

Phase 1 provides lightweight keyword search over SQLite message history.
Future phases can add local embedding/hybrid retrieval without changing callers.
"""

from __future__ import annotations

from dataclasses import dataclass

from memory.database import LocalDatabase


@dataclass(frozen=True)
class RetrievalHit:
    message_id: int
    session_id: str
    role: str
    content: str
    created_at: str


class MemoryRetriever:
    """Searches stored local conversation records."""

    def __init__(self, database: LocalDatabase) -> None:
        self._db = database

    def search_keyword(
        self,
        query: str,
        limit: int = 5,
        session_id: str | None = None,
    ) -> list[RetrievalHit]:
        """Perform a parameterized SQLite keyword search over past messages."""
        term = query.strip()
        if not term:
            return []

        like_pattern = f"%{term}%"
        if session_id:
            rows = self._db.fetchall(
                """
                SELECT id, session_id, role, content, created_at
                FROM messages
                WHERE session_id = ? AND content LIKE ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (session_id, like_pattern, limit),
            )
        else:
            rows = self._db.fetchall(
                """
                SELECT id, session_id, role, content, created_at
                FROM messages
                WHERE content LIKE ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (like_pattern, limit),
            )

        return [
            RetrievalHit(
                message_id=int(row["id"]),
                session_id=row["session_id"],
                role=row["role"],
                content=row["content"],
                created_at=row["created_at"],
            )
            for row in rows
        ]
