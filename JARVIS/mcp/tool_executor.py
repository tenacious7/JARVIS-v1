"""Validated tool executor isolated from LLM text generation."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from mcp.tool_registry import ToolRegistry
from security.action_validator import ActionValidator
from security.permission_manager import PermissionManager


@dataclass(frozen=True)
class ToolExecutionResult:
    """Structured output returned from every tool execution attempt."""

    tool_name: str
    success: bool
    output: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    requires_confirmation: bool = False
    duration_ms: float = 0.0
    risk_level: str = ""
    scope_key: str = ""
    scope_label: str = ""
    can_remember: bool = False
    used_remembered_permission: bool = False


class ToolExecutor:
    """Validates permissions and arguments before running registered tools."""

    def __init__(
        self,
        registry: ToolRegistry,
        permission_manager: PermissionManager,
        action_validator: ActionValidator,
        logger: logging.Logger | None = None,
    ) -> None:
        self._registry = registry
        self._permissions = permission_manager
        self._validator = action_validator
        self._logger = logger or logging.getLogger("jarvis.mcp")

    def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        user_confirmed: bool = False,
    ) -> ToolExecutionResult:
        """Validate tool name, 3-level risk policy, and arguments before execution."""
        started = time.perf_counter()
        args = dict(arguments or {})

        name_check = self._validator.validate_tool_name(tool_name)
        if not name_check.valid:
            self._logger.warning("Rejected invalid tool name '%s': %s", tool_name, name_check.error)
            return ToolExecutionResult(
                tool_name=tool_name,
                success=False,
                error=name_check.error,
            )

        tool = self._registry.get(tool_name)
        if tool is None:
            return ToolExecutionResult(
                tool_name=tool_name,
                success=False,
                error=f"Tool '{tool_name}' is not registered.",
            )

        # Validate arguments BEFORE creating confirmations so malformed calls are rejected early
        arg_check = self._validator.validate_arguments(args, tool.parameters)
        if not arg_check.valid:
            self._logger.warning("Argument validation failed for '%s': %s", tool_name, arg_check.error)
            return ToolExecutionResult(
                tool_name=tool_name,
                success=False,
                error=arg_check.error,
            )

        decision = self._permissions.check_permission(
            tool_name=tool_name,
            user_confirmed=user_confirmed,
            arguments=args,
        )
        if not decision.allowed:
            self._logger.warning("Permission denied for tool '%s': %s", tool_name, decision.reason)
            return ToolExecutionResult(
                tool_name=tool_name,
                success=False,
                error=decision.reason,
                requires_confirmation=decision.requires_confirmation,
                risk_level=decision.risk_level.value,
                scope_key=decision.scope_key,
                scope_label=decision.scope_label,
                can_remember=decision.can_remember,
            )

        if tool.handler is None:
            return ToolExecutionResult(
                tool_name=tool_name,
                success=False,
                error=f"Tool '{tool_name}' has no local handler attached.",
            )

        try:
            output = tool.handler(args)
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            self._logger.info("Executed tool '%s' in %.2f ms", tool_name, duration_ms)
            return ToolExecutionResult(
                tool_name=tool_name,
                success=True,
                output=output if isinstance(output, dict) else {"result": output},
                duration_ms=duration_ms,
                risk_level=decision.risk_level.value,
                scope_key=decision.scope_key,
                scope_label=decision.scope_label,
                can_remember=decision.can_remember,
                used_remembered_permission=decision.remembered,
            )
        except Exception as exc:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            self._logger.error("Tool '%s' raised an error: %s", tool_name, exc)
            return ToolExecutionResult(
                tool_name=tool_name,
                success=False,
                error=f"Tool execution failed: {exc}",
                duration_ms=duration_ms,
                risk_level=decision.risk_level.value,
                scope_key=decision.scope_key,
                scope_label=decision.scope_label,
            )
