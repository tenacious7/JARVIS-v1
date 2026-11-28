"""Session, conversation history, summary, user facts, and task context manager."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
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
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SessionInfo:
    id: str
    title: str
    model_name: str | None
    created_at: str
    updated_at: str
    message_count: int = 0
    summary: str = ""


@dataclass(frozen=True)
class UserFact:
    id: int
    fact_key: str
    fact_value: str
    category: str
    source_session_id: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class TaskContextState:
    session_id: str
    last_user_query: str = ""
    last_topic: str = ""
    last_tool_name: str = ""
    last_tool_args: dict[str, Any] = field(default_factory=dict)
    last_tool_result: dict[str, Any] = field(default_factory=dict)
    discussed_entities: dict[str, Any] = field(default_factory=dict)
    updated_at: str = ""


# Explicit preference/fact extraction rules (conservative: avoids saving casual chatter)
_FACT_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(
            r"\bmy\s+(?:preferred|favorite|favourite|default|local)\s+(?:llm|model|ai\s+model)\s+is\s+([^\n!?;]{2,80}?)(?:\.(?:\s|$)|[!?;]|$)",
            re.I,
        ),
        "preferred_model",
        "preference",
    ),
    (
        re.compile(
            r"\bi\s+use\s+((?:qwen|llama|mistral|phi|gemma)[A-Za-z0-9 .:_/-]{0,40}?)(?:\.(?:\s|$)|[!?;\n]|$)",
            re.I,
        ),
        "preferred_model",
        "preference",
    ),
    (
        re.compile(r"\bmy\s+name\s+is\s+([A-Za-z][A-Za-z0-9 _\-]{1,40})", re.I),
        "user_name",
        "profile",
    ),
    (
        re.compile(r"\bcall\s+me\s+([A-Za-z][A-Za-z0-9 _\-]{1,40})", re.I),
        "user_name",
        "profile",
    ),
    (
        re.compile(r"\bi\s+prefer\s+(concise|short|brief|detailed|step-by-step|technical)\s+(?:answers|responses|explanations)", re.I),
        "response_style",
        "preference",
    ),
    (
        re.compile(
            r"\bmy\s+(?:favorite|favourite|preferred)\s+(?:programming\s+)?language\s+is\s+([^\n!?;]{2,50}?)(?:\.(?:\s|$)|[!?;]|$)",
            re.I,
        ),
        "preferred_language",
        "preference",
    ),
    (
        re.compile(r"\bremember\s+that\s+([^\n!?;]{4,160}?)(?:\.(?:\s|$)|[!?;]|$)", re.I),
        "explicit_note",
        "note",
    ),
]


class ConversationMemory:
    """Stores and retrieves local conversation sessions, messages, summaries, and facts."""

    def __init__(self, database: LocalDatabase, max_context_messages: int = 16) -> None:
        self._db = database
        self._max_context_messages = max(4, max_context_messages)
        self._db.connect()

    @property
    def max_context_messages(self) -> int:
        return self._max_context_messages

    def set_max_context_messages(self, value: int) -> None:
        self._max_context_messages = max(4, min(60, int(value)))

    def create_session(
        self,
        title: str = "New Conversation",
        model_name: str | None = None,
        session_id: str | None = None,
    ) -> SessionInfo:
        sid = session_id or uuid.uuid4().hex[:12]
        now = _utc_now_iso()
        clean_title = title.strip() or "New Conversation"
        self._db.execute(
            """
            INSERT INTO sessions (id, title, model_name, summary, created_at, updated_at)
            VALUES (?, ?, ?, '', ?, ?)
            """,
            (sid, clean_title, model_name, now, now),
        )
        return SessionInfo(
            id=sid,
            title=clean_title,
            model_name=model_name,
            created_at=now,
            updated_at=now,
            message_count=0,
            summary="",
        )

    def get_session(self, session_id: str) -> SessionInfo | None:
        row = self._db.fetchone(
            """
            SELECT s.id, s.title, s.model_name, s.summary, s.created_at, s.updated_at,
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
            summary=str(row["summary"] or ""),
        )

    def list_sessions(self, limit: int = 50) -> list[SessionInfo]:
        rows = self._db.fetchall(
            """
            SELECT s.id, s.title, s.model_name, s.summary, s.created_at, s.updated_at,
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
                summary=str(row["summary"] or ""),
            )
            for row in rows
        ]

    def search_sessions(self, query: str, limit: int = 25) -> list[SessionInfo]:
        """Search sessions by title or message contents."""
        term = query.strip()
        if not term:
            return self.list_sessions(limit=limit)
        like_term = f"%{term}%"
        rows = self._db.fetchall(
            """
            SELECT DISTINCT s.id, s.title, s.model_name, s.summary, s.created_at, s.updated_at,
                   (SELECT COUNT(*) FROM messages m2 WHERE m2.session_id = s.id) AS message_count
            FROM sessions s
            LEFT JOIN messages m ON m.session_id = s.id
            WHERE s.title LIKE ? OR m.content LIKE ?
            ORDER BY s.updated_at DESC
            LIMIT ?
            """,
            (like_term, like_term, limit),
        )
        return [
            SessionInfo(
                id=row["id"],
                title=row["title"],
                model_name=row["model_name"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                message_count=int(row["message_count"]),
                summary=str(row["summary"] or ""),
            )
            for row in rows
        ]

    def rename_session(self, session_id: str, new_title: str) -> bool:
        clean = new_title.strip()[:100]
        if not clean:
            return False
        now = _utc_now_iso()
        cur = self._db.execute(
            "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
            (clean, now, session_id),
        )
        return cur.rowcount > 0

    def delete_session(self, session_id: str) -> bool:
        cur = self._db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        return cur.rowcount > 0

    def update_session_summary(self, session_id: str, summary: str) -> None:
        now = _utc_now_iso()
        self._db.execute(
            "UPDATE sessions SET summary = ?, updated_at = ? WHERE id = ?",
            (summary.strip()[:1200], now, session_id),
        )

    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        model_name: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ConversationMessage:
        now = _utc_now_iso()
        meta_dict = dict(metadata or {})
        meta_json = json.dumps(meta_dict, ensure_ascii=False)
        cursor = self._db.execute(
            """
            INSERT INTO messages (session_id, role, content, model_name, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (session_id, role, content, model_name, meta_json, now),
        )
        self._db.execute(
            "UPDATE sessions SET updated_at = ?, model_name = COALESCE(?, model_name) WHERE id = ?",
            (now, model_name, session_id),
        )

        # Auto-title a brand new conversation from its first real user message
        if role == "user":
            session = self.get_session(session_id)
            if session and session.title in ("New Conversation", "Terminal Session", "Local Session"):
                snippet = " ".join(content.strip().split())
                if snippet:
                    auto_title = snippet[:56] + ("..." if len(snippet) > 56 else "")
                    self.rename_session(session_id, auto_title)

            # Extract explicit user preferences/facts conservatively
            self.extract_and_store_facts(content, session_id)

        # Maintain lightweight rolling summary once conversation exceeds context window
        self._maybe_refresh_summary(session_id)

        return ConversationMessage(
            id=int(cursor.lastrowid or 0),
            session_id=session_id,
            role=role,
            content=content,
            model_name=model_name,
            created_at=now,
            metadata=meta_dict,
        )

    def _maybe_refresh_summary(self, session_id: str) -> None:
        all_msgs = self.get_all_messages(session_id)
        if len(all_msgs) <= self._max_context_messages:
            return
        older = all_msgs[: -self._max_context_messages]
        user_topics: list[str] = []
        for msg in older:
            if msg.role == "user":
                line = " ".join(msg.content.strip().split())
                if line and len(line) > 3:
                    user_topics.append(line[:110])
        if user_topics:
            summary_lines = [f"- {t}" for t in user_topics[-8:]]
            summary = "Earlier topics in this conversation:\n" + "\n".join(summary_lines)
            self.update_session_summary(session_id, summary)

    def get_all_messages(self, session_id: str) -> list[ConversationMessage]:
        rows = self._db.fetchall(
            """
            SELECT id, session_id, role, content, model_name, metadata_json, created_at
            FROM messages
            WHERE session_id = ?
            ORDER BY id ASC
            """,
            (session_id,),
        )
        return [self._row_to_message(row) for row in rows]

    def get_recent_messages(
        self,
        session_id: str,
        limit: int | None = None,
    ) -> list[ConversationMessage]:
        effective_limit = limit if limit is not None else self._max_context_messages
        rows = self._db.fetchall(
            """
            SELECT id, session_id, role, content, model_name, metadata_json, created_at
            FROM (
                SELECT id, session_id, role, content, model_name, metadata_json, created_at
                FROM messages
                WHERE session_id = ?
                ORDER BY id DESC
                LIMIT ?
            )
            ORDER BY id ASC
            """,
            (session_id, effective_limit),
        )
        return [self._row_to_message(row) for row in rows]

    def delete_last_assistant_message(self, session_id: str) -> ConversationMessage | None:
        """Delete the latest assistant message (used for Regenerate)."""
        row = self._db.fetchone(
            """
            SELECT id, session_id, role, content, model_name, metadata_json, created_at
            FROM messages
            WHERE session_id = ? AND role = 'assistant'
            ORDER BY id DESC
            LIMIT 1
            """,
            (session_id,),
        )
        if row is None:
            return None
        msg = self._row_to_message(row)
        self._db.execute("DELETE FROM messages WHERE id = ?", (msg.id,))
        return msg

    def to_llm_messages(self, session_id: str, system_prompt: str) -> list[dict[str, Any]]:
        """Format recent conversation history for local LLM chat APIs."""
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for item in self.get_recent_messages(session_id):
            role = item.role if item.role in ("user", "assistant") else "user"
            messages.append({"role": role, "content": item.content})
        return messages

    def clear_session_messages(self, session_id: str) -> int:
        cursor = self._db.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        self._db.execute("DELETE FROM task_context WHERE session_id = ?", (session_id,))
        self.update_session_summary(session_id, "")
        return cursor.rowcount

    # ------------------------------------------------------------------
    # Long-term user facts / preferences (conservative, inspectable, deletable)
    # ------------------------------------------------------------------

    def upsert_fact(
        self,
        fact_key: str,
        fact_value: str,
        category: str = "preference",
        source_session_id: str | None = None,
    ) -> UserFact:
        now = _utc_now_iso()
        clean_key = fact_key.strip().lower()[:80]
        clean_val = fact_value.strip()[:240]
        self._db.execute(
            """
            INSERT INTO user_facts (fact_key, fact_value, category, source_session_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(fact_key) DO UPDATE SET
                fact_value = excluded.fact_value,
                category = excluded.category,
                source_session_id = excluded.source_session_id,
                updated_at = excluded.updated_at
            """,
            (clean_key, clean_val, category, source_session_id, now, now),
        )
        row = self._db.fetchone("SELECT * FROM user_facts WHERE fact_key = ?", (clean_key,))
        assert row is not None
        return self._row_to_fact(row)

    def set_fact(
        self,
        fact_key: str,
        fact_value: str,
        category: str = "preference",
        source_session_id: str | None = None,
    ) -> UserFact:
        return self.upsert_fact(
            fact_key=fact_key,
            fact_value=fact_value,
            category=category,
            source_session_id=source_session_id,
        )

    def get_fact(self, fact_key: str) -> UserFact | None:
        clean_key = fact_key.strip().lower()[:80]
        if not clean_key:
            return None
        row = self._db.fetchone("SELECT * FROM user_facts WHERE fact_key = ?", (clean_key,))
        return self._row_to_fact(row) if row is not None else None

    def list_facts(self, limit: int = 50) -> list[UserFact]:
        rows = self._db.fetchall(
            "SELECT * FROM user_facts ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        )
        return [self._row_to_fact(r) for r in rows]

    def delete_fact(self, fact_id: int) -> bool:
        cur = self._db.execute("DELETE FROM user_facts WHERE id = ?", (fact_id,))
        return cur.rowcount > 0

    def extract_and_store_facts(self, user_text: str, session_id: str) -> list[UserFact]:
        """Extract only explicit, unambiguous user preferences or stated facts."""
        text = user_text.strip()
        if not text or text.endswith("?"):
            return []

        saved: list[UserFact] = []
        for pattern, key, category in _FACT_PATTERNS:
            match = pattern.search(text)
            if match:
                val = match.group(1).strip(" .,!?;:\"'")
                if not val or len(val) < 2:
                    continue
                actual_key = key
                if key == "explicit_note":
                    actual_key = f"note_{uuid.uuid4().hex[:6]}"
                saved.append(
                    self.upsert_fact(
                        fact_key=actual_key,
                        fact_value=val,
                        category=category,
                        source_session_id=session_id,
                    )
                )
        return saved

    # ------------------------------------------------------------------
    # Active per-session task context
    # ------------------------------------------------------------------

    def get_task_context(self, session_id: str) -> TaskContextState:
        row = self._db.fetchone(
            "SELECT * FROM task_context WHERE session_id = ?",
            (session_id,),
        )
        if row is None:
            return TaskContextState(session_id=session_id)
        return TaskContextState(
            session_id=row["session_id"],
            last_user_query=str(row["last_user_query"] or ""),
            last_topic=str(row["last_topic"] or ""),
            last_tool_name=str(row["last_tool_name"] or ""),
            last_tool_args=self._safe_json_loads(row["last_tool_args_json"]),
            last_tool_result=self._safe_json_loads(row["last_tool_result_json"]),
            discussed_entities=self._safe_json_loads(row["discussed_entities_json"]),
            updated_at=str(row["updated_at"] or ""),
        )

    def update_task_context(
        self,
        session_id: str,
        last_user_query: str | None = None,
        last_topic: str | None = None,
        last_tool_name: str | None = None,
        last_tool_args: dict[str, Any] | None = None,
        last_tool_result: dict[str, Any] | None = None,
        discussed_entities: dict[str, Any] | None = None,
    ) -> TaskContextState:
        existing = self.get_task_context(session_id)
        now = _utc_now_iso()

        merged_entities = dict(existing.discussed_entities)
        if discussed_entities:
            merged_entities.update(discussed_entities)

        new_state = TaskContextState(
            session_id=session_id,
            last_user_query=last_user_query if last_user_query is not None else existing.last_user_query,
            last_topic=last_topic if last_topic is not None else existing.last_topic,
            last_tool_name=last_tool_name if last_tool_name is not None else existing.last_tool_name,
            last_tool_args=last_tool_args if last_tool_args is not None else existing.last_tool_args,
            last_tool_result=last_tool_result if last_tool_result is not None else existing.last_tool_result,
            discussed_entities=merged_entities,
            updated_at=now,
        )

        self._db.execute(
            """
            INSERT INTO task_context (
                session_id, last_user_query, last_topic, last_tool_name,
                last_tool_args_json, last_tool_result_json, discussed_entities_json, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                last_user_query = excluded.last_user_query,
                last_topic = excluded.last_topic,
                last_tool_name = excluded.last_tool_name,
                last_tool_args_json = excluded.last_tool_args_json,
                last_tool_result_json = excluded.last_tool_result_json,
                discussed_entities_json = excluded.discussed_entities_json,
                updated_at = excluded.updated_at
            """,
            (
                session_id,
                new_state.last_user_query,
                new_state.last_topic,
                new_state.last_tool_name,
                json.dumps(new_state.last_tool_args, ensure_ascii=False),
                json.dumps(new_state.last_tool_result, ensure_ascii=False),
                json.dumps(new_state.discussed_entities, ensure_ascii=False),
                now,
            ),
        )
        return new_state

    @staticmethod
    def _safe_json_loads(raw: Any) -> dict[str, Any]:
        if not raw:
            return {}
        try:
            parsed = json.loads(str(raw))
            return parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            return {}

    def _row_to_message(self, row: Any) -> ConversationMessage:
        return ConversationMessage(
            id=int(row["id"]),
            session_id=row["session_id"],
            role=row["role"],
            content=row["content"],
            model_name=row["model_name"],
            created_at=row["created_at"],
            metadata=self._safe_json_loads(row["metadata_json"]) if "metadata_json" in row.keys() else {},
        )

    @staticmethod
    def _row_to_fact(row: Any) -> UserFact:
        return UserFact(
            id=int(row["id"]),
            fact_key=row["fact_key"],
            fact_value=row["fact_value"],
            category=row["category"],
            source_session_id=row["source_session_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
