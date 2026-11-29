"""Three-level permission manager with scoped persistent consent and default-deny rules.

Risk categories:
- READ_ONLY : Safe local inspection tools (allowed automatically after argument validation).
- LOW       : Level 1 (launch approved apps, Spotify playback, media/volume, approved URLs).
              Asks on first use per narrow scope; remembers approval persistently until revoked.
- MEDIUM    : Level 2 (gracefully close a non-critical app, rename/move/create confined files).
              Requires confirmation; supports narrowly scoped time-limited consent where safe.
- HIGH      : Level 3 (permanently delete files, force-terminate processes, destructive ops).
              ALWAYS requires explicit immediate confirmation; NEVER remembered permanently.
- FORBIDDEN : Always rejected (arbitrary shell, registry edits, unknown tools).
"""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from security.permission_store import GrantedPermission, PermissionStore


class PermissionTier(str, Enum):
    READ_ONLY = "read_only"
    REQUIRES_CONFIRMATION = "requires_confirmation"
    FORBIDDEN = "forbidden"


class RiskLevel(str, Enum):
    READ_ONLY = "read_only"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    FORBIDDEN = "forbidden"


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    tier: PermissionTier
    reason: str
    requires_confirmation: bool = False
    risk_level: RiskLevel = RiskLevel.FORBIDDEN
    scope_key: str = ""
    scope_label: str = ""
    can_remember: bool = False
    remembered: bool = False
    permission_id: int | None = None


_DEFAULT_RISK_BY_TOOL: dict[str, RiskLevel] = {
    "open_application": RiskLevel.LOW,
    "desktop_launch_app": RiskLevel.LOW,
    "open_website": RiskLevel.LOW,
    "browser_open_url": RiskLevel.LOW,
    "media_control": RiskLevel.LOW,
    "spotify_control": RiskLevel.LOW,
    "open_world_monitor": RiskLevel.LOW,
    "clipboard_tool": RiskLevel.LOW,
    "browser_open_chrome": RiskLevel.LOW,
    "browser_new_tab": RiskLevel.LOW,
    "browser_switch_tab": RiskLevel.LOW,
    "browser_close_tab": RiskLevel.LOW,
    "browser_search": RiskLevel.LOW,
    "browser_click": RiskLevel.LOW,
    "browser_scroll": RiskLevel.LOW,
    "ai_chat_control": RiskLevel.LOW,
    "web_app_control": RiskLevel.LOW,
    "desktop_window_control": RiskLevel.LOW,
    "open_folder": RiskLevel.MEDIUM,
    "open_file": RiskLevel.MEDIUM,
    "create_text_file": RiskLevel.MEDIUM,
    "rename_file": RiskLevel.MEDIUM,
    "move_file": RiskLevel.MEDIUM,
    "file_write": RiskLevel.MEDIUM,
    "stop_process": RiskLevel.MEDIUM,
    "browser_type": RiskLevel.MEDIUM,
    "delete_file": RiskLevel.HIGH,
}


class PermissionManager:
    """Evaluates whether a registered tool action is permitted, remembered, or needs confirmation."""

    def __init__(
        self,
        permissions_config: dict[str, Any],
        permission_store: PermissionStore | None = None,
    ) -> None:
        self._security = permissions_config.get("security", {})
        self._store: PermissionStore | None = permission_store

        raw_policies = permissions_config.get("tool_policies", {})
        self._tool_policies: dict[str, PermissionTier] = {}
        for tool_name, tier_str in raw_policies.items():
            try:
                self._tool_policies[tool_name] = PermissionTier(str(tier_str))
            except ValueError:
                self._tool_policies[tool_name] = PermissionTier.FORBIDDEN

        raw_risks = permissions_config.get("risk_levels", {})
        self._risk_levels: dict[str, RiskLevel] = dict(_DEFAULT_RISK_BY_TOOL)
        for tool_name, risk_str in raw_risks.items():
            try:
                self._risk_levels[tool_name] = RiskLevel(str(risk_str).lower())
            except ValueError:
                self._risk_levels[tool_name] = RiskLevel.HIGH

    def attach_store(self, permission_store: PermissionStore) -> None:
        self._store = permission_store

    @property
    def store(self) -> PermissionStore | None:
        return self._store

    @property
    def allow_arbitrary_shell(self) -> bool:
        return bool(self._security.get("allow_arbitrary_shell", False))

    @property
    def max_argument_length(self) -> int:
        return int(self._security.get("max_tool_argument_length", 2048))

    def get_tool_tier(self, tool_name: str) -> PermissionTier:
        """Unknown tools default to FORBIDDEN (strict default-deny)."""
        return self._tool_policies.get(tool_name, PermissionTier.FORBIDDEN)

    def get_risk_level(self, tool_name: str, arguments: dict[str, Any] | None = None) -> RiskLevel:
        """Determine effective risk level taking high-risk arguments (e.g., force=True) into account."""
        tier = self.get_tool_tier(tool_name)
        if tier == PermissionTier.FORBIDDEN:
            return RiskLevel.FORBIDDEN
        if tier == PermissionTier.READ_ONLY:
            return RiskLevel.READ_ONLY

        args = arguments or {}
        # Force-terminating a process is ALWAYS Level 3 High Risk
        if tool_name == "stop_process" and bool(args.get("force", False)):
            return RiskLevel.HIGH
        if tool_name == "delete_file":
            return RiskLevel.HIGH
        if tool_name == "browser_type" and bool(args.get("allow_sensitive", False)):
            return RiskLevel.HIGH
        # Read-only inspection actions on multi-action tools do not modify state
        if tool_name == "ai_chat_control":
            act = str(args.get("action") or "open").lower()
            if act in ("list_chats", "read_reply"):
                return RiskLevel.READ_ONLY
            if act == "send_prompt":
                return RiskLevel.MEDIUM
        if tool_name == "web_app_control":
            act = str(args.get("action") or "open").lower()
            if act == "read":
                return RiskLevel.READ_ONLY
            if act == "send_message":
                return RiskLevel.MEDIUM
        if tool_name == "desktop_window_control" and str(args.get("action") or "focus").lower() == "list":
            return RiskLevel.READ_ONLY
        # Read-only Spotify status or clipboard read does not modify state
        if tool_name == "spotify_control" and str(args.get("action") or "").lower() == "status":
            return RiskLevel.READ_ONLY
        if tool_name == "clipboard_tool" and str(args.get("action") or "read").lower() == "read":
            return RiskLevel.READ_ONLY

        return self._risk_levels.get(tool_name, RiskLevel.HIGH)

    @staticmethod
    def compute_scope(tool_name: str, arguments: dict[str, Any] | None = None) -> tuple[str, str]:
        """Compute a narrow, human-readable permission scope key and label.

        Scopes are intentionally narrow: approving `open_application(spotify)`
        produces `app:spotify` ("Launch Spotify") and NEVER authorizes deleting
        files, changing settings, or opening unrelated applications.
        """
        args = arguments or {}

        if tool_name in ("open_application", "desktop_launch_app"):
            app = str(args.get("app_name") or args.get("application") or "unknown").strip().lower()
            display = app.title() if app else "Application"
            return f"app:{app}", f"Launch {display}"

        if tool_name == "spotify_control":
            action = str(args.get("action") or "play").strip().lower()
            if action == "open":
                return "spotify:launch", "Launch Spotify"
            if action in ("volume_up", "volume_down", "mute"):
                return "media:volume", "Adjust system audio volume"
            return "spotify:playback", "Control Spotify music playback"

        if tool_name == "media_control":
            action = str(args.get("action") or "play_pause").strip().lower()
            if action in ("volume_up", "volume_down", "mute"):
                return "media:volume", "Adjust system audio volume"
            return "media:playback", "Control local media playback"

        if tool_name in ("open_website", "browser_open_url"):
            raw_url = str(args.get("url") or "").strip()
            host = urllib.parse.urlparse(raw_url).netloc.lower() or raw_url.lower()
            return f"site:{host}", f"Open website {host}"

        if tool_name == "stop_process":
            proc_name = str(args.get("process_name") or "").strip().lower()
            pid = args.get("pid")
            mode = "force_kill" if bool(args.get("force", False)) else "close"
            target = proc_name or f"pid_{pid}"
            label_mode = "Force-terminate" if mode == "force_kill" else "Gracefully close"
            return f"process:{mode}:{target}", f"{label_mode} {proc_name or f'PID {pid}'}"

        if tool_name in ("open_folder", "open_file", "create_text_file", "rename_file", "move_file", "delete_file"):
            raw_path = str(args.get("path") or args.get("source_path") or "").strip()
            leaf = Path(raw_path).name if raw_path else "file"
            return f"file:{tool_name}:{raw_path.lower()}", f"{tool_name.replace('_', ' ').title()} ({leaf})"

        if tool_name == "browser_open_chrome":
            return "browser:chrome", "Open Chrome browser with DOM control"

        if tool_name in ("browser_new_tab", "browser_switch_tab", "browser_close_tab"):
            return "browser:tabs", "Manage Chrome browser tabs"

        if tool_name == "browser_search":
            return "browser:search", "Search in Chrome browser"

        if tool_name in ("browser_click", "browser_scroll"):
            return "browser:dom", "Click and scroll inside Chrome tabs"

        if tool_name == "browser_type":
            if bool(args.get("allow_sensitive", False)):
                return "browser:type:sensitive", "Type into sensitive browser field"
            return "browser:type", "Type text into Chrome input fields"

        if tool_name == "ai_chat_control":
            app = str(args.get("app") or "ai").strip().lower()
            act = str(args.get("action") or "open").strip().lower()
            if act == "send_prompt":
                return f"ai_chat:{app}:send", f"Send prompt to {app.title()}"
            return f"ai_chat:{app}", f"Control {app.title()} in Chrome"

        if tool_name == "web_app_control":
            app = str(args.get("app") or "web").strip().lower()
            act = str(args.get("action") or "open").strip().lower()
            if act == "send_message":
                return f"webapp:{app}:send", f"Send message on {app.title()}"
            return f"webapp:{app}", f"Control {app.title()} in Chrome"

        if tool_name == "desktop_window_control":
            app = str(args.get("app_name") or "window").strip().lower()
            return f"desktop:window:{app}", f"Switch to or control {app.title()}"

        return f"tool:{tool_name}", f"Run {tool_name}"

    def check_permission(
        self,
        tool_name: str,
        user_confirmed: bool = False,
        arguments: dict[str, Any] | None = None,
    ) -> PermissionDecision:
        """Evaluate execution permission using 3-level risk rules and SQLite permission memory."""
        tier = self.get_tool_tier(tool_name)
        risk = self.get_risk_level(tool_name, arguments)
        scope_key, scope_label = self.compute_scope(tool_name, arguments)

        if tier == PermissionTier.FORBIDDEN or risk == RiskLevel.FORBIDDEN:
            return PermissionDecision(
                allowed=False,
                tier=PermissionTier.FORBIDDEN,
                risk_level=RiskLevel.FORBIDDEN,
                reason=f"Tool '{tool_name}' is forbidden by security policy.",
                scope_key=scope_key,
                scope_label=scope_label,
                can_remember=False,
            )

        if tier == PermissionTier.READ_ONLY or risk == RiskLevel.READ_ONLY:
            return PermissionDecision(
                allowed=True,
                tier=PermissionTier.READ_ONLY,
                risk_level=RiskLevel.READ_ONLY,
                reason=f"Tool '{tool_name}' permitted as read-only action.",
                scope_key=scope_key,
                scope_label=scope_label,
                can_remember=False,
            )

        # LEVEL 3 — HIGH RISK: always requires immediate explicit confirmation; NEVER remembered
        if risk == RiskLevel.HIGH:
            if user_confirmed:
                return PermissionDecision(
                    allowed=True,
                    tier=tier,
                    risk_level=RiskLevel.HIGH,
                    reason=f"High-risk tool '{tool_name}' explicitly confirmed by user.",
                    requires_confirmation=True,
                    scope_key=scope_key,
                    scope_label=scope_label,
                    can_remember=False,
                )
            return PermissionDecision(
                allowed=False,
                tier=tier,
                risk_level=RiskLevel.HIGH,
                reason=(
                    f"High-risk action '{scope_label}' always requires explicit confirmation "
                    "immediately before execution."
                ),
                requires_confirmation=True,
                scope_key=scope_key,
                scope_label=scope_label,
                can_remember=False,
            )

        # LEVEL 1 (LOW) & LEVEL 2 (MEDIUM): check persistent scoped permission first
        if not user_confirmed and self._store is not None:
            remembered = self._store.lookup_active(tool_name=tool_name, scope_key=scope_key)
            if remembered is not None:
                self._store.mark_used(
                    permission_id=remembered.id,
                    tool_name=tool_name,
                    scope_key=scope_key,
                    risk_level=remembered.risk_level,
                )
                return PermissionDecision(
                    allowed=True,
                    tier=tier,
                    risk_level=risk,
                    reason=f"Permitted via remembered scoped consent: {remembered.scope_label}.",
                    requires_confirmation=False,
                    scope_key=scope_key,
                    scope_label=scope_label,
                    can_remember=True,
                    remembered=True,
                    permission_id=remembered.id,
                )

        if user_confirmed:
            return PermissionDecision(
                allowed=True,
                tier=tier,
                risk_level=risk,
                reason=f"Tool '{tool_name}' explicitly confirmed by user.",
                requires_confirmation=True,
                scope_key=scope_key,
                scope_label=scope_label,
                can_remember=(risk in (RiskLevel.LOW, RiskLevel.MEDIUM)),
            )

        return PermissionDecision(
            allowed=False,
            tier=tier,
            risk_level=risk,
            reason=f"Action '{scope_label}' ({risk.value} risk) requires user confirmation.",
            requires_confirmation=True,
            scope_key=scope_key,
            scope_label=scope_label,
            can_remember=(risk in (RiskLevel.LOW, RiskLevel.MEDIUM)),
        )

    def remember_approval(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        pending_action_id: str = "",
        expires_in_hours: float | None = None,
    ) -> GrantedPermission | None:
        """Persist a narrowly scoped approval if permitted by risk level."""
        if self._store is None:
            return None
        risk = self.get_risk_level(tool_name, arguments)
        if risk not in (RiskLevel.LOW, RiskLevel.MEDIUM):
            return None
        scope_key, scope_label = self.compute_scope(tool_name, arguments)
        return self._store.grant_permission(
            tool_name=tool_name,
            scope_key=scope_key,
            scope_label=scope_label,
            risk_level=risk.value,
            arguments=arguments,
            expires_in_hours=expires_in_hours,
            pending_action_id=pending_action_id,
        )

    def register_default_policy(self, tool_name: str, tier: PermissionTier) -> None:
        """Register a fallback policy only if not already configured in YAML."""
        if tool_name not in self._tool_policies:
            self._tool_policies[tool_name] = tier

    def get_high_risk_policies(self) -> list[dict[str, str]]:
        """Return static summary of Level 3 high-risk and forbidden safeguards for the GUI."""
        return [
            {
                "action": "Permanently delete files (delete_file)",
                "category": "high",
                "policy": "Always requires immediate confirmation; never remembered.",
            },
            {
                "action": "Force-terminate running processes (stop_process force=true)",
                "category": "high",
                "policy": "Requires second-stage explicit confirmation; critical OS processes remain blocked.",
            },
            {
                "action": "Arbitrary shell commands (shell_execute)",
                "category": "forbidden",
                "policy": "Strictly blocked by default-deny security policy.",
            },
            {
                "action": "Windows registry, firewall, startup, or admin commands",
                "category": "forbidden",
                "policy": "Strictly blocked; never executed automatically.",
            },
        ]
