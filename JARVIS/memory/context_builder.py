"""Conversational context builder and reference resolver.

Ensures Ollama ALWAYS receives rich, properly ordered conversational context:
1. System prompt with tool protocol and memory-safety instructions
2. Remembered user facts & preferences (from SQLite user_facts)
3. Conversation summary (for long sessions exceeding the recent window)
4. Active task context (last query, last tool result, discussed entities like top process)
5. Resolved conversational reference notes ("try again", "explain the second one",
   "what did I ask earlier", "make it shorter", "close it", etc.)
6. Relevant earlier messages from this conversation or cross-session FTS5 recall
7. Chronologically ordered recent messages from the active session ONLY
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from memory.conversation_memory import (
    ConversationMemory,
    ConversationMessage,
    TaskContextState,
    UserFact,
)
from memory.retrieval import MemoryRetriever, RetrievalHit

_ORDINAL_MAP = {
    "first": 1, "1st": 1, "one": 1, "1": 1,
    "second": 2, "2nd": 2, "two": 2, "2": 2,
    "third": 3, "3rd": 3, "three": 3, "3": 3,
    "fourth": 4, "4th": 4, "four": 4, "4": 4,
    "fifth": 5, "5th": 5, "five": 5, "5": 5,
    "sixth": 6, "6th": 6, "six": 6, "6": 6,
}

_RETRY_PATTERNS = (
    re.compile(r"\btry\s+again\b", re.I),
    re.compile(r"\bsearch\s+again\b", re.I),
    re.compile(r"\bcheck\s+(?:that|the)\s+(?:information|info|thing|topic).*(?:earlier|before|asked)\b", re.I),
    re.compile(r"\b(?:asked|asked\s+you)\s+(?:about\s+)?earlier\b", re.I),
    re.compile(r"\bdo\s+(?:that|it)\s+again\b", re.I),
    re.compile(r"\bopen\s+the\s+same\s+(?:thing|app|file|site|one)\s+again\b", re.I),
)

_ORDINAL_REF_RE = re.compile(
    r"\b(?:explain|elaborate\s+on|tell\s+me\s+more\s+about|expand\s+on|about|what\s+is)\s+"
    r"(?:the\s+)?(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|sixth|6th|\d+)\s*"
    r"(?:one|option|item|point|suggestion|step|tip)?\b",
    re.I,
)

_CONTINUATION_PATTERNS = (
    re.compile(r"^\s*(?:continue|go\s+on|keep\s+going|more|next)\s*[.!?]?\s*$", re.I),
    re.compile(r"\bmake\s+it\s+(?:shorter|longer|simpler|brief|concise)\b", re.I),
    re.compile(r"\buse\s+the\s+previous\s+example\b", re.I),
    re.compile(r"\bcompare\s+it\s+with\s+the\s+previous\s+one\b", re.I),
    re.compile(r"\bwhat\s+were\s+you\s+saying\b", re.I),
    re.compile(r"\bwhat\s+did\s+i\s+ask\s+(?:earlier|before)\b", re.I),
)

_CROSS_SESSION_CUE_RE = re.compile(
    r"\b(?:earlier\s+conversation|previous\s+chat|last\s+time|earlier|before|did\s+i\s+tell\s+you|which\s+model\s+did\s+i|remember\s+when)\b",
    re.I,
)

_PRONOUN_ACTION_RE = re.compile(
    r"\b(?:close|stop|kill|terminate|end|open|delete|rename)\s+(?:it|that|that\s+app|that\s+application|that\s+process|the\s+same\s+one)\b",
    re.I,
)


@dataclass(frozen=True)
class ReferenceResolution:
    reference_type: str | None = None
    resolved_query: str | None = None
    resolved_item: str | None = None
    resolved_entity: dict[str, Any] = field(default_factory=dict)
    explanation: str = ""


@dataclass(frozen=True)
class BuiltConversationContext:
    llm_messages: list[dict[str, Any]]
    resolution: ReferenceResolution
    recalled_cross_session: list[RetrievalHit]
    relevant_facts: list[UserFact]
    task_context: TaskContextState


class ContextBuilder:
    """Constructs ordered, memory-grounded LLM message lists for every turn."""

    def __init__(
        self,
        memory: ConversationMemory,
        retriever: MemoryRetriever,
        allow_cross_session_recall: bool = True,
    ) -> None:
        self._memory = memory
        self._retriever = retriever
        self.allow_cross_session_recall = allow_cross_session_recall

    def resolve_references(
        self,
        user_text: str,
        recent_messages: list[ConversationMessage],
        task_context: TaskContextState,
    ) -> ReferenceResolution:
        """Resolve conversational references from recent history and active task context."""
        text = user_text.strip()

        # 1. Ordinal item reference ("Explain the second one", "Tell me more about #3")
        ord_match = _ORDINAL_REF_RE.search(text)
        if ord_match:
            token = ord_match.group(1).lower()
            idx = _ORDINAL_MAP.get(token)
            if idx is None and token.isdigit():
                idx = int(token)
            last_assistant = self._find_last_message(recent_messages, role="assistant")
            if idx and last_assistant:
                items = self.extract_list_items(last_assistant.content)
                if 1 <= idx <= len(items):
                    chosen = items[idx - 1]
                    return ReferenceResolution(
                        reference_type="ordinal_item",
                        resolved_item=chosen,
                        explanation=(
                            f"The user is referring to item #{idx} from your immediately preceding "
                            f"assistant response: \"{chosen}\"."
                        ),
                    )

        # 2. Retry / earlier question reference ("Try again. Check the information I asked about earlier.")
        if any(pat.search(text) for pat in _RETRY_PATTERNS):
            original_user_msg = self._find_original_substantive_query(recent_messages, current_text=text)
            target_query = original_user_msg or task_context.last_user_query
            if target_query:
                return ReferenceResolution(
                    reference_type="retry_earlier_request",
                    resolved_query=target_query,
                    explanation=(
                        f"The user is asking you to retry or revisit their earlier request: "
                        f"\"{target_query}\". Address that original request directly."
                    ),
                )

        # 3. Pronoun action reference ("Close it", "Close that application")
        if _PRONOUN_ACTION_RE.search(text):
            entities = task_context.discussed_entities
            if entities:
                return ReferenceResolution(
                    reference_type="entity_action",
                    resolved_entity=dict(entities),
                    explanation=(
                        f"The user's pronoun ('it' / 'that application') refers to the active task "
                        f"entity discussed just prior: {entities}."
                    ),
                )

        # 4. General continuation / meta-reference ("Continue", "Make it shorter", "What did I ask earlier?")
        if any(pat.search(text) for pat in _CONTINUATION_PATTERNS):
            prev_user = self._find_original_substantive_query(recent_messages, current_text=text)
            prev_asst = self._find_last_message(recent_messages, role="assistant")
            parts: list[str] = []
            if prev_user:
                parts.append(f"Earlier user question: \"{prev_user}\".")
            if prev_asst:
                parts.append(f"Most recent assistant reply excerpt: \"{prev_asst.content[:280]}\".")
            if parts:
                return ReferenceResolution(
                    reference_type="continuation",
                    resolved_query=prev_user,
                    explanation=" ".join(parts),
                )

        return ReferenceResolution()

    def build(
        self,
        session_id: str,
        current_user_text: str,
        base_system_prompt: str,
        include_current_user_message: bool = True,
    ) -> BuiltConversationContext:
        """Assemble the complete, ordered message stack for Ollama."""
        session = self._memory.get_session(session_id)
        recent = self._memory.get_recent_messages(session_id)
        task_ctx = self._memory.get_task_context(session_id)
        facts = self._memory.list_facts(limit=25)

        # If current_user_text was already stored as the newest message, exclude it when resolving prior turns
        prior_messages = list(recent)
        if prior_messages and prior_messages[-1].role == "user" and prior_messages[-1].content.strip() == current_user_text.strip():
            prior_messages = prior_messages[:-1]

        resolution = self.resolve_references(
            user_text=current_user_text,
            recent_messages=prior_messages,
            task_context=task_ctx,
        )

        # Retrieve relevant earlier messages inside THIS session if the session is long
        older_same_session_hits: list[RetrievalHit] = []
        recent_ids = {m.id for m in recent}
        search_seed = resolution.resolved_query or current_user_text
        if session and session.message_count > self._memory.max_context_messages:
            candidates = self._retriever.search_keyword(
                query=search_seed,
                limit=4,
                session_id=session_id,
            )
            older_same_session_hits = [h for h in candidates if h.message_id not in recent_ids]

        # Retrieve relevant snippets from OTHER conversations ONLY when appropriate (and clearly labeled)
        recalled_cross_session: list[RetrievalHit] = []
        if self.allow_cross_session_recall and (
            _CROSS_SESSION_CUE_RE.search(current_user_text)
            or (not recent and len(MemoryRetriever.extract_search_terms(current_user_text)) > 0)
        ):
            recalled_cross_session = self._retriever.search_keyword(
                query=search_seed,
                limit=4,
                exclude_session_id=session_id,
            )

        # Compose grounded memory context block inside the system prompt
        memory_sections: list[str] = [base_system_prompt]

        memory_sections.append(
            "MEMORY & ACCURACY RULES:\n"
            "- Rely on the conversation history and remembered facts below to understand follow-up questions and references.\n"
            "- Never invent or fabricate memories, user preferences, or past conversations.\n"
            "- If the user asks about something not present in the provided history or facts, clearly state that you could not find it in stored memory."
        )

        if facts:
            fact_lines = [f"- {f.fact_key}: {f.fact_value}" for f in facts]
            memory_sections.append("REMEMBERED USER FACTS & PREFERENCES:\n" + "\n".join(fact_lines))

        if session and session.summary:
            memory_sections.append(f"CONVERSATION SUMMARY (EARLIER IN THIS SESSION):\n{session.summary}")

        if task_ctx.last_user_query or task_ctx.last_tool_name or task_ctx.discussed_entities:
            ctx_lines: list[str] = []
            if task_ctx.last_user_query:
                ctx_lines.append(f"- Last substantive user request: {task_ctx.last_user_query}")
            if task_ctx.last_tool_name:
                ctx_lines.append(f"- Last executed tool: {task_ctx.last_tool_name}")
            if task_ctx.discussed_entities:
                ctx_lines.append(f"- Active discussed entity: {task_ctx.discussed_entities}")
            memory_sections.append("ACTIVE TASK CONTEXT:\n" + "\n".join(ctx_lines))

        if resolution.explanation:
            memory_sections.append(f"RESOLVED CONTEXT REFERENCE:\n{resolution.explanation}")

        if older_same_session_hits:
            older_lines = [
                f"- [{h.created_at}] {h.role}: {h.content[:260]}"
                for h in sorted(older_same_session_hits, key=lambda x: x.message_id)
            ]
            memory_sections.append(
                "RELEVANT EARLIER MESSAGES FROM THIS CONVERSATION:\n" + "\n".join(older_lines)
            )

        if recalled_cross_session:
            cross_lines = [
                f"- [Session '{h.session_title}' | {h.created_at}] {h.role}: {h.content[:260]}"
                for h in sorted(recalled_cross_session, key=lambda x: x.message_id)
            ]
            memory_sections.append(
                "RELEVANT EXCERPTS FROM PREVIOUS CONVERSATIONS (SEPARATE SESSIONS — USE ONLY IF RELEVANT):\n"
                + "\n".join(cross_lines)
            )

        full_system_prompt = "\n\n".join(memory_sections)

        llm_messages: list[dict[str, Any]] = [{"role": "system", "content": full_system_prompt}]

        # Append chronologically ordered recent messages from THIS session ONLY (prevents cross-session leakage)
        for msg in recent:
            if msg.role in ("user", "assistant"):
                llm_messages.append({"role": msg.role, "content": msg.content})

        # Ensure current user turn is appended if it wasn't already persisted prior to build()
        if include_current_user_message:
            if not (
                len(llm_messages) > 1
                and llm_messages[-1]["role"] == "user"
                and llm_messages[-1]["content"].strip() == current_user_text.strip()
            ):
                llm_messages.append({"role": "user", "content": current_user_text})

        return BuiltConversationContext(
            llm_messages=llm_messages,
            resolution=resolution,
            recalled_cross_session=recalled_cross_session,
            relevant_facts=facts,
            task_context=task_ctx,
        )

    @staticmethod
    def extract_list_items(text: str) -> list[str]:
        """Extract numbered or bulleted items from an assistant response."""
        numbered: list[str] = []
        bulleted: list[str] = []
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            num_match = re.match(r"^(?:\d+[\.\)]\s+)(.+)$", line)
            if num_match:
                numbered.append(num_match.group(1).strip())
                continue
            bul_match = re.match(r"^(?:[-*•]\s+)(.+)$", line)
            if bul_match:
                bulleted.append(bul_match.group(1).strip())
        return numbered if numbered else bulleted

    @staticmethod
    def _find_last_message(
        messages: list[ConversationMessage],
        role: str,
    ) -> ConversationMessage | None:
        for msg in reversed(messages):
            if msg.role == role:
                return msg
        return None

    @staticmethod
    def _find_original_substantive_query(
        messages: list[ConversationMessage],
        current_text: str,
    ) -> str | None:
        """Walk backwards through user messages to locate the last substantive non-meta request."""
        for msg in reversed(messages):
            if msg.role != "user":
                continue
            candidate = msg.content.strip()
            if not candidate or candidate.lower() == current_text.strip().lower():
                continue
            if candidate.startswith("/"):
                continue
            if any(pat.search(candidate) for pat in _RETRY_PATTERNS):
                continue
            if any(pat.search(candidate) for pat in _CONTINUATION_PATTERNS):
                continue
            return candidate
        return None
