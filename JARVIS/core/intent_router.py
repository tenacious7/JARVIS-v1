"""Intent router separating slash commands, explicit tool queries, and LLM chat."""

from __future__ import annotations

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


class IntentRouter:
    """Classifies user text into slash commands, safe direct tools, or LLM conversation."""

    def route(self, user_input: str) -> RoutedIntent:
        text = user_input.strip()
        if not text:
            return RoutedIntent(intent_type=IntentType.EMPTY, raw_text="")

        if text.startswith("/"):
            parts = text.split()
            command = parts[0].lower()
            args = parts[1:]
            return RoutedIntent(
                intent_type=IntentType.COMMAND,
                raw_text=text,
                command=command,
                command_args=args,
            )

        lower = text.lower()
        if lower in ("what time is it", "what time is it?", "current time", "local time"):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="get_local_time",
                tool_args={},
            )

        return RoutedIntent(intent_type=IntentType.CHAT, raw_text=text)
