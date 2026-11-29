"""Central MCP integration manager registering all verified local & Windows tools.

Bridges built-in system, desktop/Spotify, confined file, and optional web search tools
plus future external MCP stdio/SSE servers under a unified discovery and
three-level permission-validated execution interface.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from agents.desktop.desktop_tools import DesktopAgentPlugin
from agents.desktop.spotify_controller import SpotifyController
from agents.files.file_tools import FileAgentPlugin
from agents.system.system_tools import SystemAgentPlugin
from agents.utilities.utility_tools import UtilitiesAgentPlugin
from agents.web.browser_dom_tools import BrowserDOMAgentPlugin
from agents.web.chrome_dom_controller import ChromeDOMController
from agents.web.search_tools import WebSearchAgentPlugin
from mcp.tool_executor import ToolExecutionResult, ToolExecutor
from mcp.tool_registry import ToolDefinition, ToolRegistry
from security.action_validator import ActionValidator
from security.permission_manager import PermissionManager, PermissionTier


@dataclass(frozen=True)
class MCPServerEndpoint:
    """Configuration descriptor for future external local MCP servers (stdio/SSE)."""

    name: str
    transport: str  # "stdio" or "sse"
    target: str
    enabled: bool = False


class MCPManager:
    """Manages registered local tools, plugin agents, and future MCP client connections."""

    def __init__(
        self,
        permission_manager: PermissionManager,
        action_validator: ActionValidator,
        project_root: Path | None = None,
        approved_directories: list[Path] | None = None,
        internet_search_enabled: bool = True,
        spotify_controller: SpotifyController | None = None,
        favourite_playlist_provider: Callable[[], str] | None = None,
        chrome_controller: ChromeDOMController | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._logger = logger or logging.getLogger("jarvis.mcp")
        self._permissions = permission_manager
        self._project_root = (project_root or Path.cwd()).resolve()
        default_workspace = self._project_root / "data" / "workspace"
        self._approved_directories = list(approved_directories or [default_workspace])
        self._spotify_controller = spotify_controller
        self._favourite_playlist_provider = favourite_playlist_provider
        self._chrome_controller = chrome_controller or ChromeDOMController(
            managed_profile_dir=self._project_root / "data" / "chrome_dom_profile",
            logger=self._logger,
        )
        self.desktop_plugin: DesktopAgentPlugin | None = None
        self.browser_plugin = BrowserDOMAgentPlugin(controller=self._chrome_controller)
        self.web_plugin = WebSearchAgentPlugin(enabled=internet_search_enabled)
        self.utilities_plugin = UtilitiesAgentPlugin(
            project_root=self._project_root,
            internet_enabled=internet_search_enabled,
        )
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

    def set_internet_search_enabled(self, enabled: bool) -> None:
        self.web_plugin.enabled = bool(enabled)
        self.utilities_plugin.enabled = bool(enabled)

    def initialize(self) -> None:
        """Register all verified local agent plugin tools and meta-discovery tool."""
        if self._initialized:
            return

        default_workspace = self._project_root / "data" / "workspace"
        self.desktop_plugin = DesktopAgentPlugin(
            approved_directories=self._approved_directories,
            spotify_controller=self._spotify_controller,
            favourite_playlist_provider=self._favourite_playlist_provider,
        )
        plugins = [
            SystemAgentPlugin(),
            self.desktop_plugin,
            FileAgentPlugin(
                approved_directories=self._approved_directories,
                default_workspace=default_workspace,
            ),
            self.web_plugin,
            self.browser_plugin,
            self.utilities_plugin,
        ]

        for plugin in plugins:
            for tool in plugin.get_tools():
                self.register_tool(tool)

        self.register_tool(
            ToolDefinition(
                name="list_available_tools",
                description="List all registered Jarvis MCP tools and their permission tiers.",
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
        bypass_cache: bool = False,
        timeout_seconds: float | None = None,
    ) -> ToolExecutionResult:
        return self.executor.execute(
            tool_name=tool_name,
            arguments=arguments,
            user_confirmed=user_confirmed,
            bypass_cache=bypass_cache,
            timeout_seconds=timeout_seconds,
        )

    def execute_batch(
        self,
        calls: list[tuple[str, dict[str, Any]]],
        user_confirmed: bool = False,
        timeout_seconds: float | None = None,
    ) -> list[ToolExecutionResult]:
        return self.executor.execute_batch(
            calls=calls,
            user_confirmed=user_confirmed,
            timeout_seconds=timeout_seconds,
        )

    def clear_cache(self) -> None:
        self.executor.clear_cache()

    def shutdown(self) -> None:
        self.browser_plugin.close()
        self.web_plugin.close()
        self.executor.shutdown()

    def status_summary(self) -> dict[str, Any]:
        tools = self.registry.list_tools()
        return {
            "initialized": self._initialized,
            "registered_tool_count": len(tools),
            "read_only_count": sum(1 for t in tools if t.permission_tier == PermissionTier.READ_ONLY),
            "confirmation_count": sum(
                1 for t in tools if t.permission_tier == PermissionTier.REQUIRES_CONFIRMATION
            ),
            "registered_tools": [t.name for t in tools],
            "external_servers": list(self._servers.keys()),
            "internet_search_enabled": self.web_plugin.enabled,
        }

    def _tool_list_available_tools(self, _args: dict[str, Any]) -> dict[str, Any]:
        return {"source_type": "local_system", "tools": self.discover_tools()}
