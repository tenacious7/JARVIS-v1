"""Central MCP integration manager.

Bridges built-in Phase 1 read-only tools and future external MCP servers
(desktop, browser, system, media agents) under a unified discovery and
security-validated execution interface.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from mcp.tool_executor import ToolExecutionResult, ToolExecutor
from mcp.tool_registry import ToolDefinition, ToolRegistry
from security.action_validator import ActionValidator
from security.permission_manager import PermissionManager, PermissionTier
from utils.diagnostics import collect_system_diagnostics


@dataclass(frozen=True)
class MCPServerEndpoint:
    """Configuration descriptor for future external local MCP servers (stdio/SSE)."""

    name: str
    transport: str  # "stdio" or "sse"
    target: str
    enabled: bool = False


class MCPManager:
    """Manages local registered tools and future MCP client connections."""

    def __init__(
        self,
        permission_manager: PermissionManager,
        action_validator: ActionValidator,
        logger: logging.Logger | None = None,
    ) -> None:
        self._logger = logger or logging.getLogger("jarvis.mcp")
        self._permissions = permission_manager
        self.registry = ToolRegistry()
        self.executor = ToolExecutor(
            registry=self.registry,
            permission_manager=permission_manager,
            action_validator=action_validator,
            logger=self._logger,
        )
        self._servers: dict[str, MCPServerEndpoint] = {}
        self._initialized = False

    @property
    def is_initialized(self) -> bool:
        return self._initialized

    def initialize(self) -> None:
        """Register Phase 1 safe read-only diagnostic tools."""
        if self._initialized:
            return

        self.register_tool(
            ToolDefinition(
                name="get_local_time",
                description="Return the current local system date and time.",
                parameters={},
                permission_tier=PermissionTier.READ_ONLY,
                source="builtin",
                handler=self._tool_get_local_time,
            )
        )
        self.register_tool(
            ToolDefinition(
                name="get_system_summary",
                description="Return lightweight host OS, Python, CPU count, and total RAM diagnostics.",
                parameters={},
                permission_tier=PermissionTier.READ_ONLY,
                source="builtin",
                handler=self._tool_get_system_summary,
            )
        )
        self.register_tool(
            ToolDefinition(
                name="list_available_tools",
                description="List all registered Jarvis tools and their permission tiers.",
                parameters={},
                permission_tier=PermissionTier.READ_ONLY,
                source="builtin",
                handler=self._tool_list_available_tools,
            )
        )

        self._initialized = True
        self._logger.info(
            "MCP Manager initialized with %d registered tool(s).",
            len(self.registry.list_tools()),
        )

    def register_tool(self, tool: ToolDefinition) -> None:
        self._permissions.register_default_policy(tool.name, tool.permission_tier)
        self.registry.register(tool)

    def register_server(self, endpoint: MCPServerEndpoint) -> None:
        """Register a local external MCP server endpoint for future phases."""
        self._servers[endpoint.name] = endpoint

    def discover_tools(self) -> list[dict[str, Any]]:
        return self.registry.list_schemas()

    def execute_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        user_confirmed: bool = False,
    ) -> ToolExecutionResult:
        return self.executor.execute(
            tool_name=tool_name,
            arguments=arguments,
            user_confirmed=user_confirmed,
        )

    def status_summary(self) -> dict[str, Any]:
        return {
            "initialized": self._initialized,
            "registered_tool_count": len(self.registry.list_tools()),
            "registered_tools": [t.name for t in self.registry.list_tools()],
            "external_servers": list(self._servers.keys()),
        }

    @staticmethod
    def _tool_get_local_time(_args: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now().astimezone()
        return {
            "local_time": now.strftime("%Y-%m-%d %H:%M:%S %Z"),
            "iso": now.isoformat(timespec="seconds"),
        }

    @staticmethod
    def _tool_get_system_summary(_args: dict[str, Any]) -> dict[str, Any]:
        return collect_system_diagnostics()

    def _tool_list_available_tools(self, _args: dict[str, Any]) -> dict[str, Any]:
        return {"tools": self.discover_tools()}
