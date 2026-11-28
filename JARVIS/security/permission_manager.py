"""Permission manager enforcing default-deny policies for tool execution."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class PermissionTier(str, Enum):
    READ_ONLY = "read_only"
    REQUIRES_CONFIRMATION = "requires_confirmation"
    FORBIDDEN = "forbidden"


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    tier: PermissionTier
    reason: str
    requires_confirmation: bool = False


class PermissionManager:
    """Evaluates whether a registered tool is permitted to execute."""

    def __init__(self, permissions_config: dict[str, Any]) -> None:
        self._security = permissions_config.get("security", {})
        raw_policies = permissions_config.get("tool_policies", {})
        self._tool_policies: dict[str, PermissionTier] = {}
        for tool_name, tier_str in raw_policies.items():
            try:
                self._tool_policies[tool_name] = PermissionTier(str(tier_str))
            except ValueError:
                self._tool_policies[tool_name] = PermissionTier.FORBIDDEN

    @property
    def allow_arbitrary_shell(self) -> bool:
        return bool(self._security.get("allow_arbitrary_shell", False))

    @property
    def max_argument_length(self) -> int:
        return int(self._security.get("max_tool_argument_length", 2048))

    def get_tool_tier(self, tool_name: str) -> PermissionTier:
        """Unknown tools default to FORBIDDEN (strict default-deny)."""
        return self._tool_policies.get(tool_name, PermissionTier.FORBIDDEN)

    def check_permission(
        self,
        tool_name: str,
        user_confirmed: bool = False,
    ) -> PermissionDecision:
        """Evaluate execution permission for a named tool."""
        tier = self.get_tool_tier(tool_name)

        if tier == PermissionTier.FORBIDDEN:
            return PermissionDecision(
                allowed=False,
                tier=tier,
                reason=f"Tool '{tool_name}' is forbidden by security policy.",
            )

        if tier == PermissionTier.REQUIRES_CONFIRMATION:
            if user_confirmed:
                return PermissionDecision(
                    allowed=True,
                    tier=tier,
                    reason=f"Tool '{tool_name}' explicitly confirmed by user.",
                    requires_confirmation=True,
                )
            return PermissionDecision(
                allowed=False,
                tier=tier,
                reason=f"Tool '{tool_name}' requires explicit user confirmation.",
                requires_confirmation=True,
            )

        return PermissionDecision(
            allowed=True,
            tier=tier,
            reason=f"Tool '{tool_name}' permitted as read-only action.",
        )

    def register_default_policy(self, tool_name: str, tier: PermissionTier) -> None:
        """Register a fallback policy only if not already configured in YAML."""
        if tool_name not in self._tool_policies:
            self._tool_policies[tool_name] = tier
