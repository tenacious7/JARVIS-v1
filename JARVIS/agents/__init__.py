"""Future domain agent plugin interface (desktop, browser, system, media).

Phase 1 intentionally keeps domain automation agents unimplemented until
the core orchestrator, local LLM detection, memory, and security layers
are verified. Future phases plug into MCPManager via BaseAgentPlugin.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from mcp.tool_registry import ToolDefinition


class BaseAgentPlugin(ABC):
    """Contract for Phase 2+ domain agent packages (desktop, browser, system, media)."""

    domain: str = "generic"

    @abstractmethod
    def get_tools(self) -> list[ToolDefinition]:
        """Return validated ToolDefinition entries to register with MCPManager."""
