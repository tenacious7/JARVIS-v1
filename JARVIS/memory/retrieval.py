"""Local SQLite FTS5 & keyword memory retrieval across current and older conversations."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from memory.database import LocalDatabase

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "could", "did", "do",
    "does", "earlier", "for", "from", "had", "has", "have", "how", "i", "in",
    "is", "it", "last", "me", "my", "of", "on", "or", "please", "previous",
    "remember", "said", "show", "tell", "that", "the", "this", "to", "told",
    "use", "was", "we", "were", "what", "when", "where", "which", "who", "with",
    "you", "your", "about", "again", "check", "find", "info", "information",
}


@dataclass(frozen=True)
class RetrievalHit:
    message_id: int
    session_id: str
    role: str
    content: str
    created_at: str
    session_title: str = ""
    score: float = 0.0


class MemoryRetriever:
    """Searches stored local conversation records using SQLite FTS5 with LIKE fallback."""

    def __init__(self, database: LocalDatabase) -> None:
        self._db = database

    @staticmethod
    def extract_search_terms(query: str) -> list[str]:
        tokens = re.findall(r"[A-Za-z0-9_.\-]+", query.lower())
        filtered: list[str] = []
        seen: set[str] = set()
        for tok in tokens:
            clean = tok.strip(".-_")
            if len(clean) < 2 or clean in _STOPWORDS:
                continue
            if clean not in seen:
                seen.add(clean)
                filtered.append(clean)
        return filtered[:8]

    def search_keyword(
        self,
        query: str,
        limit: int = 5,
        session_id: str | None = None,
        exclude_session_id: str | None = None,
    ) -> list[RetrievalHit]:
        """Search messages using FTS5 (when enabled) with safe parameterized LIKE fallback."""
        term = query.strip()
        if not term:
            return []

        if self._db.fts5_enabled:
            hits = self._search_fts5(
                term=term,
                limit=limit,
                session_id=session_id,
                exclude_session_id=exclude_session_id,
            )
            if hits:
                return hits

        return self._search_like(
            term=term,
            limit=limit,
            session_id=session_id,
            exclude_session_id=exclude_session_id,
        )

    def _search_fts5(
        self,
        term: str,
        limit: int,
        session_id: str | None,
        exclude_session_id: str | None,
    ) -> list[RetrievalHit]:
        keywords = self.extract_search_terms(term)
        if not keywords:
            return []
        fts_query = " OR ".join(f'"{kw}"' for kw in keywords)

        sql = """
            SELECT m.id, m.session_id, m.role, m.content, m.created_at,
                   s.title AS session_title, bm25(messages_fts) AS rank
            FROM messages_fts
            JOIN messages m ON m.id = messages_fts.rowid
            JOIN sessions s ON s.id = m.session_id
            WHERE messages_fts MATCH ?
        """
        params: list[object] = [fts_query]
        if session_id:
            sql += " AND m.session_id = ?"
            params.append(session_id)
        if exclude_session_id:
            sql += " AND m.session_id != ?"
            params.append(exclude_session_id)

        sql += " ORDER BY rank ASC, m.id DESC LIMIT ?"
        params.append(limit)

        try:
            rows = self._db.fetchall(sql, tuple(params))
        except sqlite3.OperationalError:
            return []

        return [
            RetrievalHit(
                message_id=int(row["id"]),
                session_id=row["session_id"],
                role=row["role"],
                content=row["content"],
                created_at=row["created_at"],
                session_title=str(row["session_title"] or ""),
                score=float(row["rank"] or 0.0),
            )
            for row in rows
        ]

    def _search_like(
        self,
        term: str,
        limit: int,
        session_id: str | None,
        exclude_session_id: str | None,
    ) -> list[RetrievalHit]:
        keywords = self.extract_search_terms(term) or [term]
        clauses = ["m.content LIKE ?" for _ in keywords]
        params: list[object] = [f"%{kw}%" for kw in keywords]

        sql = f"""
            SELECT m.id, m.session_id, m.role, m.content, m.created_at,
                   s.title AS session_title
            FROM messages m
            JOIN sessions s ON s.id = m.session_id
            WHERE ({' OR '.join(clauses)})
        """
        if session_id:
            sql += " AND m.session_id = ?"
            params.append(session_id)
        if exclude_session_id:
            sql += " AND m.session_id != ?"
            params.append(exclude_session_id)

        sql += " ORDER BY m.id DESC LIMIT ?"
        params.append(limit)

        rows = self._db.fetchall(sql, tuple(params))
        return [
            RetrievalHit(
                message_id=int(row["id"]),
                session_id=row["session_id"],
                role=row["role"],
                content=row["content"],
                created_at=row["created_at"],
                session_title=str(row["session_title"] or ""),
                score=0.0,
            )
            for row in rows
        ]
