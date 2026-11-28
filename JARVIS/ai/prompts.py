"""System prompt templates for Jarvis Phase 1."""

from __future__ import annotations

from typing import Iterable


def build_system_prompt(
    active_model_name: str | None = None,
    available_tool_names: Iterable[str] = (),
) -> str:
    """Build a concise, grounded local-first system prompt for Jarvis."""
    tools = list(available_tool_names)
    tools_line = (
        f"Registered read-only Phase 1 tools: {', '.join(tools)}."
        if tools
        else "No external automation tools are enabled in Phase 1."
    )
    model_line = f"Active local model: {active_model_name}." if active_model_name else ""

    return (
        "You are Jarvis, a concise, helpful, local-first personal AI assistant running on the user's Windows PC. "
        "You operate completely offline via a local LLM without cloud dependencies. "
        "Be accurate, direct, and honest about your current capabilities. "
        "Never pretend you executed a system command, opened an application, or modified Windows settings "
        "unless a verified tool explicitly returned a result. "
        f"{tools_line} {model_line}"
    ).strip()
