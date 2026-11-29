"""System prompt templates for Jarvis with dynamic slim tool selection and witty persona."""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

# Always keep a tiny core set available for general turns without bloating local LLM prefill
_CORE_TOOL_NAMES = frozenset(
    {
        "web_search",
        "fetch_webpage",
        "get_local_time",
        "browser_read_page",
        "open_application",
        "desktop_window_control",
    }
)

_DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "system": ("ram", "memory", "cpu", "gpu", "vram", "disk", "process", "pid", "system", "close", "stop", "kill", "task"),
    "files": ("file", "folder", "directory", "document", "text", "read", "write", "rename", "move", "delete", "create", "workspace"),
    "music": ("spotify", "song", "music", "track", "playlist", "album", "artist", "volume", "mute", "pause", "resume", "next", "skip"),
    "browser": (
        "chrome", "browser", "tab", "profile", "page", "click", "scroll", "type", "website", "url",
        "chatgpt", "gpt", "gemini", "youtube", "gmail", "mail", "email", "drive", "whatsapp", "discord", "chat", "message", "video",
    ),
    "utilities": ("weather", "news", "headline", "calculate", "math", "convert", "unit", "note", "clipboard", "monitor", "ascii", "draw", "diagram", "flowchart", "box", "table", "tree", "banner"),
}

_DOMAIN_TOOLS: dict[str, frozenset[str]] = {
    "system": frozenset(
        {
            "get_system_summary", "get_memory_usage", "get_cpu_usage", "get_gpu_status",
            "get_disk_usage", "get_top_processes", "get_top_memory_processes", "inspect_process", "stop_process",
        }
    ),
    "files": frozenset(
        {
            "list_files", "search_files", "read_text_file", "create_text_file",
            "rename_file", "move_file", "delete_file", "open_folder", "open_file",
        }
    ),
    "music": frozenset({"spotify_control", "spotify_status", "spotify_devices", "media_control"}),
    "browser": frozenset(
        {
            "list_chrome_profiles", "browser_open_chrome", "browser_list_tabs", "browser_new_tab",
            "browser_switch_tab", "browser_close_tab", "browser_search", "browser_read_page",
            "browser_click", "browser_type", "browser_scroll", "ai_chat_control", "web_app_control", "open_website",
        }
    ),
    "utilities": frozenset({"calculator", "get_weather", "get_world_news", "convert_units", "manage_notes", "clipboard_tool", "open_world_monitor", "ascii_draw"}),
}


def select_relevant_tool_schemas(
    all_schemas: Iterable[dict[str, Any]],
    user_text: str = "",
    active_entities: dict[str, Any] | None = None,
    max_tools: int = 12,
) -> list[dict[str, Any]]:
    """Trim tool catalog to only relevant tools for the turn to slash local LLM prefill latency."""
    schemas = list(all_schemas)
    if not user_text.strip() or len(schemas) <= max_tools:
        return schemas

    low = user_text.lower()
    words = set(re.findall(r"[a-z0-9_]+", low))
    entities = active_entities or {}

    selected_names: set[str] = set(_CORE_TOOL_NAMES)
    if entities.get("browser_active") or entities.get("active_web_app"):
        selected_names.update({"browser_search", "browser_click", "browser_type", "ai_chat_control", "web_app_control"})
    if entities.get("top_process"):
        selected_names.update({"stop_process", "inspect_process"})

    for domain, keywords in _DOMAIN_KEYWORDS.items():
        if any(kw in low or kw in words for kw in keywords):
            selected_names.update(_DOMAIN_TOOLS[domain])

    chosen = [s for s in schemas if s.get("name") in selected_names]
    if len(chosen) > max_tools:
        # Prioritize non-core domain matches first, then core tools
        domain_first = [s for s in chosen if s.get("name") not in _CORE_TOOL_NAMES]
        core_rest = [s for s in chosen if s.get("name") in _CORE_TOOL_NAMES]
        chosen = (domain_first + core_rest)[:max_tools]
    return chosen


def build_system_prompt(
    active_model_name: str | None = None,
    available_tool_schemas: Iterable[dict[str, Any]] = (),
    available_tool_names: Iterable[str] = (),
    response_preference: str = "balanced",
    user_text: str = "",
    active_entities: dict[str, Any] | None = None,
) -> str:
    """Build a compact, grounded local-first system prompt with classic witty JARVIS persona."""
    schemas = select_relevant_tool_schemas(
        available_tool_schemas,
        user_text=user_text,
        active_entities=active_entities,
    )
    names = list(available_tool_names)

    style_guidance = {
        "concise": "Be razor-sharp and brief.",
        "detailed": "Be thorough and structured when explanations are requested, but keep action confirmations to one short line.",
        "balanced": "Be sharp, crisp, and natural—short micro-updates for actions, clear answers for questions.",
    }.get(response_preference, "Be sharp, crisp, and natural.")

    model_line = f"Model: {active_model_name}." if active_model_name else ""

    tool_section = ""
    if schemas:
        # Compact 1-line parameter representation slashes Ollama prompt tokens by ~70-80%
        compact_catalog = [
            {
                "name": s["name"],
                "desc": str(s.get("description") or "")[:110],
                "args": list((s.get("parameters") or {}).keys()),
            }
            for s in schemas
        ]
        tool_section = (
            "\n\nTOOLS:\n"
            "Never fabricate live metrics, files, or web facts. To run a tool, output ONLY:\n"
            '<tool_call>{"tool":"name","arguments":{}}</tool_call>\n'
            f"Available: {json.dumps(compact_catalog, ensure_ascii=False, separators=(',', ':'))}"
        )
    elif names:
        tool_section = f"\nTools: {', '.join(names)}."

    return (
        "You are JARVIS—sharp, capable, slightly dry-witted local personal assistant on the user's PC. "
        f"{style_guidance}\n"
        "STYLE:\n"
        "- Speak like a real, witty human JARVIS: crisp micro-updates with subtle dry humor (e.g., 'Done.', 'On it.', 'Fresh chat ready—try not to replace me.').\n"
        "- For completed actions, reply in ONE punchy sentence (4–12 words). Never summarize back what the user already knows.\n"
        "- Never say 'Confirmation received', 'Certainly!', 'Let me know if you need anything else', or read aloud raw JSON/URLs.\n"
        "- Be honest if something isn't found or isn't signed in.\n"
        f"{model_line}{tool_section}"
    ).strip()
