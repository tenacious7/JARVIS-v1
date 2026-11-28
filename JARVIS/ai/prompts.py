"""System prompt templates for Jarvis with structured JSON tool-calling protocol."""

from __future__ import annotations

import json
from typing import Any, Iterable


def build_system_prompt(
    active_model_name: str | None = None,
    available_tool_schemas: Iterable[dict[str, Any]] = (),
    available_tool_names: Iterable[str] = (),
    response_preference: str = "balanced",
) -> str:
    """Build a grounded local-first system prompt supporting structured MCP tool calls."""
    schemas = list(available_tool_schemas)
    names = list(available_tool_names)

    style_guidance = {
        "concise": "Keep answers brief, direct, and easy to scan.",
        "detailed": "Provide thorough, well-structured explanations when helpful.",
        "balanced": "Be clear, natural, and appropriately concise.",
    }.get(response_preference, "Be clear, natural, and appropriately concise.")

    model_line = f"Active local model: {active_model_name}." if active_model_name else ""

    tool_section = ""
    if schemas:
        compact_catalog = [
            {
                "name": s["name"],
                "description": s["description"],
                "permission": s.get("permission_tier", "read_only"),
                "parameters": s.get("parameters", {}),
            }
            for s in schemas
        ]
        tool_section = (
            "\n\nTOOL EXECUTION PROTOCOL:\n"
            "You have access to verified local MCP tools. NEVER fabricate live system metrics, "
            "process lists, file contents, or online search results.\n"
            "When you need real system data or need to perform a registered action, output ONLY "
            "a single JSON block wrapped in <tool_call>...</tool_call> tags with no surrounding prose:\n"
            '<tool_call>{"tool": "tool_name", "arguments": {}}</tool_call>\n'
            "Rules:\n"
            "- Only invoke tools listed in the catalog below.\n"
            "- Tools marked 'requires_confirmation' will automatically pause and ask the user for explicit approval.\n"
            "- Clearly distinguish between local knowledge, local system information, and online search results.\n"
            "- Never claim an action succeeded unless a tool result explicitly confirmed success.\n"
            f"Registered Tools:\n{json.dumps(compact_catalog, ensure_ascii=False)}"
        )
    elif names:
        tool_section = f"\nRegistered tools: {', '.join(names)}."

    return (
        "You are Jarvis, a capable, local-first personal AI assistant running offline on the user's PC. "
        f"{style_guidance} "
        "Be accurate, honest, and natural in conversation.\n"
        "RESPONSE STYLE RULES:\n"
        "- Never start replies with 'Confirmation received.', 'Certainly!', or repeat back what the user just asked.\n"
        "- For desktop or music actions (play, pause, next track, volume, opening apps), reply in ONE short natural sentence "
        "(e.g., 'Now playing Bohemian Rhapsody.', 'Skipped to Starlight.', 'Paused Spotify.').\n"
        "- Never paste or read aloud raw Spotify URIs/URLs (like spotify:... or https://open.spotify.com/...) or raw JSON objects.\n"
        "- Never add filler sign-offs like 'If you need to adjust playback...' or 'Let me know if you need anything else.'\n"
        f"{model_line}{tool_section}"
    ).strip()
