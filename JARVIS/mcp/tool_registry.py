"""Structured MCP tool definitions and central tool registry.

Inspired by Friday's decoupled MCP tool layer (MIT) and OpenJarvis's tool
metadata design (Apache-2.0). All tools expose explicit input/output schemas
and permission tiers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from security.permission_manager import PermissionTier

ToolHandler = Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class ToolDefinition:
    """Structured definition of a registered local or MCP tool."""

    name: str
    description: str
    parameters: dict[str, dict[str, Any]] = field(default_factory=dict)
    permission_tier: PermissionTier = PermissionTier.READ_ONLY
    source: str = "builtin"
    handler: ToolHandler | None = None

    def to_schema(self) -> dict[str, Any]:
        """Return a structured JSON-serializable schema for discovery."""
        return {
            "name": self.name,
            "description": self.description,
            "source": self.source,
            "permission_tier": self.permission_tier.value,
            "parameters": self.parameters,
        }


class ToolRegistry:
    """Central registry of validated tools discoverable by the orchestrator."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Tool '{tool.name}' is already registered.")
        self._tools[tool.name] = tool

    def unregister(self, name: str) -> bool:
        return self._tools.pop(name, None) is not None

    def get(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def list_tools(self) -> list[ToolDefinition]:
        return list(self._tools.values())

    def list_schemas(self) -> list[dict[str, Any]]:
        return [tool.to_schema() for tool in self._tools.values()]

    def has_tool(self, name: str) -> bool:
        return name in self._tools
