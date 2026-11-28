"""Validated tool executor with bounded read-only concurrency, safe TTL caching, and timeouts."""

from __future__ import annotations

import concurrent.futures
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from mcp.tool_registry import ToolRegistry
from security.action_validator import ActionValidator
from security.permission_manager import PermissionManager, PermissionTier

# Safe short-TTL caches strictly for read-only tools where brief reuse avoids redundant OS/network stalls.
# State-changing tools and `get_local_time` are NEVER cached.
_READ_ONLY_CACHE_TTL_SECONDS: dict[str, float] = {
    "get_system_summary": 2.5,
    "get_memory_usage": 2.0,
    "get_cpu_usage": 2.0,
    "get_gpu_status": 2.5,
    "get_disk_usage": 10.0,
    "list_installed_apps": 20.0,
    "list_available_tools": 30.0,
    "web_search": 60.0,
    "fetch_webpage": 60.0,
}
_MAX_CACHE_ENTRIES = 64
_DEFAULT_TOOL_TIMEOUT_SECONDS = 25.0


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
    cached: bool = False


class ToolExecutor:
    """Validates permissions and arguments, caches safe read-only results, and supports concurrent read-only batches."""

    def __init__(
        self,
        registry: ToolRegistry,
        permission_manager: PermissionManager,
        action_validator: ActionValidator,
        logger: logging.Logger | None = None,
        max_workers: int = 4,
    ) -> None:
        self._registry = registry
        self._permissions = permission_manager
        self._validator = action_validator
        self._logger = logger or logging.getLogger("jarvis.mcp")
        self._cache_lock = threading.Lock()
        self._cache: dict[str, tuple[float, ToolExecutionResult]] = {}
        self._pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=max(2, min(4, max_workers)),
            thread_name_prefix="jarvis-tool",
        )

    def clear_cache(self) -> None:
        with self._cache_lock:
            self._cache.clear()

    def shutdown(self) -> None:
        self.clear_cache()
        self._pool.shutdown(wait=False, cancel_futures=True)

    @staticmethod
    def _make_cache_key(tool_name: str, args: dict[str, Any]) -> str:
        return f"{tool_name}:{json.dumps(args, sort_keys=True, default=str)}"

    def _get_cached(self, tool_name: str, args: dict[str, Any]) -> ToolExecutionResult | None:
        ttl = _READ_ONLY_CACHE_TTL_SECONDS.get(tool_name)
        if not ttl:
            return None
        key = self._make_cache_key(tool_name, args)
        now = time.monotonic()
        with self._cache_lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            expires_at, cached_res = entry
            if now >= expires_at:
                self._cache.pop(key, None)
                return None
            return ToolExecutionResult(
                tool_name=cached_res.tool_name,
                success=cached_res.success,
                output=dict(cached_res.output),
                error=cached_res.error,
                requires_confirmation=cached_res.requires_confirmation,
                duration_ms=0.0,
                risk_level=cached_res.risk_level,
                scope_key=cached_res.scope_key,
                scope_label=cached_res.scope_label,
                can_remember=cached_res.can_remember,
                used_remembered_permission=cached_res.used_remembered_permission,
                cached=True,
            )

    def _put_cached(self, tool_name: str, args: dict[str, Any], result: ToolExecutionResult) -> None:
        ttl = _READ_ONLY_CACHE_TTL_SECONDS.get(tool_name)
        if not ttl or not result.success:
            return
        # Never cache unavailable/offline web errors so recovery is immediate when network returns
        if tool_name in ("web_search", "fetch_webpage") and not result.output.get("available", True):
            return
        key = self._make_cache_key(tool_name, args)
        now = time.monotonic()
        with self._cache_lock:
            if len(self._cache) >= _MAX_CACHE_ENTRIES:
                # Evict expired or oldest entry
                expired_keys = [k for k, (exp, _) in self._cache.items() if now >= exp]
                for k in expired_keys:
                    self._cache.pop(k, None)
                if len(self._cache) >= _MAX_CACHE_ENTRIES:
                    oldest_key = min(self._cache.items(), key=lambda item: item[1][0])[0]
                    self._cache.pop(oldest_key, None)
            self._cache[key] = (now + ttl, result)

    def execute(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        user_confirmed: bool = False,
        bypass_cache: bool = False,
        timeout_seconds: float | None = None,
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

        if not bypass_cache and decision.tier == PermissionTier.READ_ONLY:
            cached = self._get_cached(tool_name, args)
            if cached is not None:
                return cached

        eff_timeout = _DEFAULT_TOOL_TIMEOUT_SECONDS if timeout_seconds is None else float(timeout_seconds)
        try:
            if eff_timeout > 0:
                future = self._pool.submit(tool.handler, args)
                output = future.result(timeout=eff_timeout)
            else:
                output = tool.handler(args)

            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            self._logger.info("Executed tool '%s' in %.2f ms", tool_name, duration_ms)
            res = ToolExecutionResult(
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
            if decision.tier == PermissionTier.READ_ONLY:
                self._put_cached(tool_name, args, res)
            return res
        except concurrent.futures.TimeoutError:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            self._logger.error("Tool '%s' timed out after %.1f s", tool_name, eff_timeout)
            return ToolExecutionResult(
                tool_name=tool_name,
                success=False,
                error=f"Tool '{tool_name}' timed out after {eff_timeout:.1f}s.",
                duration_ms=duration_ms,
                risk_level=decision.risk_level.value,
                scope_key=decision.scope_key,
                scope_label=decision.scope_label,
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

    def execute_batch(
        self,
        calls: list[tuple[str, dict[str, Any]]],
        user_confirmed: bool = False,
        timeout_seconds: float | None = None,
    ) -> list[ToolExecutionResult]:
        """Run independent read-only tool calls concurrently while strictly serializing mutating tools."""
        if not calls:
            return []
        if len(calls) == 1:
            name, args = calls[0]
            return [self.execute(name, args, user_confirmed=user_confirmed, timeout_seconds=timeout_seconds)]

        all_read_only = all(
            self._permissions.get_tool_tier(name) == PermissionTier.READ_ONLY
            for name, _ in calls
        )
        if not all_read_only:
            # Never parallelize state-changing or confirmation-guarded operations
            return [
                self.execute(name, args, user_confirmed=user_confirmed, timeout_seconds=timeout_seconds)
                for name, args in calls
            ]

        futures: list[concurrent.futures.Future[ToolExecutionResult]] = [
            self._pool.submit(
                self.execute,
                name,
                args,
                user_confirmed=user_confirmed,
                timeout_seconds=timeout_seconds,
            )
            for name, args in calls
        ]
        results: list[ToolExecutionResult] = []
        for (name, _args), fut in zip(calls, futures):
            try:
                results.append(fut.result(timeout=(timeout_seconds or _DEFAULT_TOOL_TIMEOUT_SECONDS) + 2.0))
            except Exception as exc:
                results.append(
                    ToolExecutionResult(
                        tool_name=name,
                        success=False,
                        error=f"Concurrent tool execution failed: {exc}",
                    )
                )
        return results
