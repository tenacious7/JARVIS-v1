"""Intent router classifying slash commands, verified system intents, and LLM chat."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class IntentType(str, Enum):
    COMMAND = "command"
    TOOL_REQUEST = "tool_request"
    CHAT = "chat"
    EMPTY = "empty"


@dataclass(frozen=True)
class RoutedIntent:
    intent_type: IntentType
    raw_text: str
    command: str | None = None
    command_args: list[str] = field(default_factory=list)
    tool_name: str | None = None
    tool_args: dict[str, Any] = field(default_factory=dict)
    summarize_with_llm: bool = False


_TIME_PATTERNS = (
    re.compile(r"^\s*(?:what\s+(?:is\s+the\s+|time\s+is\s+it)|current\s+time|local\s+time|what\s+day\s+is\s+it|today'?s?\s+date)\??\s*$", re.I),
)
_RAM_PATTERNS = (
    re.compile(r"\b(?:how\s+much\s+ram|check\s+(?:my\s+)?ram|ram\s+usage|memory\s+usage)\b", re.I),
)
_CPU_PATTERNS = (
    re.compile(r"\b(?:cpu\s+usage|check\s+(?:my\s+)?cpu|how\s+much\s+cpu)\b", re.I),
)
_GPU_PATTERNS = (
    re.compile(r"\b(?:gpu\s+usage|vram\s+usage|check\s+(?:my\s+)?(?:gpu|vram))\b", re.I),
)
_TOP_MEM_PROC_PATTERNS = (
    re.compile(r"\b(?:which|what)\s+(?:process|app|application|program)s?\s+(?:is\s+|are\s+)?(?:using|consuming)\s+the\s+most(?:\s+(?:ram|memory))?\b", re.I),
    re.compile(r"\btop\s+(?:memory|ram)\s+process(?:es)?\b", re.I),
)
_TOP_CPU_PROC_PATTERNS = (
    re.compile(r"\b(?:which|what)\s+(?:process|app|application|program)s?\s+(?:is\s+|are\s+)?(?:using|consuming)\s+the\s+most\s+cpu\b", re.I),
    re.compile(r"\btop\s+cpu\s+process(?:es)?\b", re.I),
)
_CLOSE_REFERENCED_APP_RE = re.compile(
    r"^\s*(?:close|stop|terminate|kill|end)\s+(?:it|that|that\s+app|that\s+application|that\s+process)\s*[.!?]?\s*$",
    re.I,
)


class IntentRouter:
    """Routes user text to slash commands, high-confidence local tools, or LLM conversation."""

    def route(
        self,
        user_input: str,
        discussed_entities: dict[str, Any] | None = None,
    ) -> RoutedIntent:
        text = user_input.strip()
        if not text:
            return RoutedIntent(intent_type=IntentType.EMPTY, raw_text="")

        if text.startswith("/"):
            parts = text.split()
            return RoutedIntent(
                intent_type=IntentType.COMMAND,
                raw_text=text,
                command=parts[0].lower(),
                command_args=parts[1:],
            )

        if any(p.search(text) for p in _TIME_PATTERNS):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="get_local_time",
                tool_args={},
            )

        if any(p.search(text) for p in _TOP_MEM_PROC_PATTERNS):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="get_top_memory_processes",
                tool_args={"limit": 6},
                summarize_with_llm=False,
            )

        if any(p.search(text) for p in _TOP_CPU_PROC_PATTERNS):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="get_top_processes",
                tool_args={"sort_by": "cpu", "limit": 6},
                summarize_with_llm=False,
            )

        if any(p.search(text) for p in _RAM_PATTERNS):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="get_memory_usage",
                tool_args={},
            )

        if any(p.search(text) for p in _CPU_PATTERNS):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="get_cpu_usage",
                tool_args={},
            )

        if any(p.search(text) for p in _GPU_PATTERNS):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="get_gpu_status",
                tool_args={},
            )

        if _CLOSE_REFERENCED_APP_RE.match(text) and discussed_entities:
            top_proc = discussed_entities.get("top_process")
            if isinstance(top_proc, dict) and top_proc.get("pid"):
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="stop_process",
                    tool_args={
                        "pid": int(top_proc["pid"]),
                        "process_name": str(top_proc.get("name") or ""),
                        "force": False,
                    },
                )

        return RoutedIntent(intent_type=IntentType.CHAT, raw_text=text)
