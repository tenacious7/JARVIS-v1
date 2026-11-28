"""Optional, honest online web search tool.

Remains optional and clearly distinguishes online results from local
knowledge and local system information. Never fabricates results if
disabled or offline.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from agents import BaseAgentPlugin
from mcp.tool_registry import ToolDefinition
from security.permission_manager import PermissionTier


class WebSearchAgentPlugin(BaseAgentPlugin):
    """Provides optional DuckDuckGo Instant Answer lookup with strict offline honesty."""

    domain = "web"

    def __init__(self, enabled: bool = True, timeout_seconds: float = 6.0) -> None:
        self.enabled = enabled
        self.timeout_seconds = timeout_seconds

    def get_tools(self) -> list[ToolDefinition]:
        return [
            ToolDefinition(
                name="web_search",
                description=(
                    "Optional online search for public reference topics. "
                    "Returns online results clearly tagged as retrieved online information, "
                    "or reports transparently if offline/disabled."
                ),
                parameters={
                    "query": {"type": "string", "required": True, "description": "Search topic or question."},
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="web",
                handler=self.tool_web_search,
            ),
        ]

    def tool_web_search(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args["query"]).strip()
        if not query:
            raise ValueError("Search query cannot be empty.")

        if not self.enabled:
            return {
                "source_type": "online_search",
                "available": False,
                "query": query,
                "detail": "Online search is currently disabled in Jarvis settings.",
            }

        encoded = urllib.parse.urlencode(
            {"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"}
        )
        url = f"https://api.duckduckgo.com/?{encoded}"
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Jarvis-Local-Assistant/1.0"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            return {
                "source_type": "online_search",
                "available": False,
                "query": query,
                "detail": f"Online search is currently unavailable or offline ({exc}).",
            }

        abstract = str(data.get("AbstractText") or "").strip()
        abstract_url = str(data.get("AbstractURL") or "").strip()
        heading = str(data.get("Heading") or "").strip()

        related: list[dict[str, str]] = []
        for item in data.get("RelatedTopics", [])[:5]:
            if isinstance(item, dict) and item.get("Text"):
                related.append(
                    {
                        "text": str(item.get("Text")),
                        "url": str(item.get("FirstURL") or ""),
                    }
                )

        if not abstract and not related:
            return {
                "source_type": "online_search",
                "available": True,
                "found": False,
                "query": query,
                "detail": "No instant online summary was returned for this query.",
            }

        return {
            "source_type": "online_search",
            "available": True,
            "found": True,
            "query": query,
            "heading": heading,
            "summary": abstract,
            "url": abstract_url,
            "related": related,
        }
