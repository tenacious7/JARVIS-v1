"""Deterministic confirmation state machine preventing repeated prompts & duplicate execution.

Every guarded action receives a unique pending_action_id and explicit lifecycle:
    pending -> approved -> executed
    pending -> cancelled
    pending -> expired

Guarantees:
- A pending action can execute at most once (atomic lock-protected state transition).
- Natural confirmations ("yes", "okay", "proceed", "confirm", "go ahead", "do it")
  resolve the active pending action directly without looping back through the LLM.
- Natural cancellations ("no", "cancel", "stop", "don't do it") cancel it cleanly.
- Unrelated messages are never mistaken for confirmation.
- Expired, cancelled, or already-executed action IDs are rejected safely.
"""

from __future__ import annotations

import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any


class ConfirmationStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    EXECUTED = "executed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


@dataclass
class PendingAction:
    id: str
    session_id: str
    tool_name: str
    arguments: dict[str, Any]
    originating_request: str
    scope_key: str
    scope_label: str
    risk_level: str
    summary: str
    warning: str = ""
    can_remember: bool = False
    created_at: str = ""
    expires_at: str = ""
    created_monotonic: float = 0.0
    ttl_seconds: float = 300.0
    status: ConfirmationStatus = ConfirmationStatus.PENDING
    execution_note: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "tool_name": self.tool_name,
            "arguments": dict(self.arguments),
            "originating_request": self.originating_request,
            "scope_key": self.scope_key,
            "scope_label": self.scope_label,
            "risk_level": self.risk_level,
            "summary": self.summary,
            "warning": self.warning,
            "can_remember": self.can_remember,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "status": self.status.value,
        }


# Strict, unambiguous natural confirmation & cancellation patterns.
# Anything outside these patterns returns None so unrelated chat is NEVER mistaken for consent.
_APPROVE_RE = re.compile(
    r"^\s*(?:"
    r"y|yes|yeah|yep|yup|sure|ok|okay|k|confirm|confirmed|proceed|go\s+ahead|"
    r"do\s+it|please\s+do|yes\s+please|go\s+for\s+it|allow|approve|approved|"
    r"yes,?\s*(?:please|do\s+it|go\s+ahead|proceed|open\s+it|play\s+it|close\s+it|run\s+it|confirm)|"
    r"okay,?\s*(?:do\s+it|go\s+ahead|proceed|open\s+it|play\s+it)|"
    r"sure,?\s*(?:do\s+it|go\s+ahead|proceed)"
    r")\s*[.!?]*\s*$",
    re.I,
)

_CANCEL_RE = re.compile(
    r"^\s*(?:"
    r"n|no|nope|nah|cancel|cancel\s+that|cancel\s+it|stop|abort|decline|reject|"
    r"don'?t|do\s+not|don'?t\s+do\s+(?:it|that)|do\s+not\s+do\s+(?:it|that)|"
    r"never\s*mind|nevermind|no\s+thanks|no,?\s*(?:cancel|stop|don'?t)"
    r")\s*[.!?]*\s*$",
    re.I,
)


class ConfirmationManager:
    """Thread-safe state machine managing pending confirmations per session."""

    def __init__(self, default_ttl_seconds: float = 300.0) -> None:
        self._default_ttl = max(5.0, float(default_ttl_seconds))
        self._lock = threading.Lock()
        self._actions: dict[str, PendingAction] = {}
        self._session_order: dict[str, list[str]] = {}

    @staticmethod
    def classify_reply(user_text: str) -> str | None:
        """Return 'approve', 'cancel', or None for unrelated user text."""
        text = (user_text or "").strip()
        if not text or len(text) > 80:
            return None
        if _APPROVE_RE.match(text):
            return "approve"
        if _CANCEL_RE.match(text):
            return "cancel"
        return None

    def create_pending(
        self,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        originating_request: str,
        scope_key: str,
        scope_label: str,
        risk_level: str,
        summary: str,
        warning: str = "",
        can_remember: bool = False,
        ttl_seconds: float | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> PendingAction:
        """Create a new unique pending action, deduplicating identical active requests."""
        now_mono = time.monotonic()
        now_utc = datetime.now(timezone.utc)
        ttl = float(ttl_seconds) if ttl_seconds is not None else self._default_ttl
        expires_utc = now_utc + timedelta(seconds=ttl)

        with self._lock:
            self._expire_stale_locked(now_mono)

            # Reuse an identical active pending action instead of spawning duplicate prompts
            for existing_id in reversed(self._session_order.get(session_id, [])):
                existing = self._actions.get(existing_id)
                if (
                    existing is not None
                    and existing.status == ConfirmationStatus.PENDING
                    and existing.tool_name == tool_name
                    and existing.scope_key == scope_key
                    and existing.arguments == arguments
                ):
                    return existing

            action_id = f"act_{uuid.uuid4().hex[:12]}"
            action = PendingAction(
                id=action_id,
                session_id=session_id,
                tool_name=tool_name,
                arguments=dict(arguments),
                originating_request=originating_request,
                scope_key=scope_key,
                scope_label=scope_label,
                risk_level=risk_level,
                summary=summary,
                warning=warning,
                can_remember=bool(can_remember and risk_level != "high"),
                created_at=now_utc.isoformat(),
                expires_at=expires_utc.isoformat(),
                created_monotonic=now_mono,
                ttl_seconds=ttl,
                status=ConfirmationStatus.PENDING,
                metadata=dict(metadata or {}),
            )
            self._actions[action_id] = action
            self._session_order.setdefault(session_id, []).append(action_id)
            return action

    def get(self, action_id: str) -> PendingAction | None:
        with self._lock:
            self._expire_stale_locked(time.monotonic())
            return self._actions.get(action_id)

    def get_active_for_session(self, session_id: str) -> PendingAction | None:
        """Return the most recent still-pending, non-expired action for a session."""
        with self._lock:
            self._expire_stale_locked(time.monotonic())
            for action_id in reversed(self._session_order.get(session_id, [])):
                action = self._actions.get(action_id)
                if action is not None and action.status == ConfirmationStatus.PENDING:
                    return action
            return None

    def list_pending_for_session(self, session_id: str) -> list[PendingAction]:
        with self._lock:
            self._expire_stale_locked(time.monotonic())
            result: list[PendingAction] = []
            for action_id in self._session_order.get(session_id, []):
                action = self._actions.get(action_id)
                if action is not None and action.status == ConfirmationStatus.PENDING:
                    result.append(action)
            return result

    def claim_for_execution(self, action_id: str) -> tuple[PendingAction | None, str | None]:
        """Atomically transition PENDING -> APPROVED so an action can never execute twice.

        Returns (action, None) on success, or (existing_or_none, error_reason) on rejection.
        """
        with self._lock:
            self._expire_stale_locked(time.monotonic())
            action = self._actions.get(action_id)
            if action is None:
                return None, "Confirmation request was not found."
            if action.status == ConfirmationStatus.EXPIRED:
                return action, "That confirmation request has expired. Please request the action again."
            if action.status == ConfirmationStatus.CANCELLED:
                return action, "That confirmation request was already cancelled."
            if action.status in (ConfirmationStatus.APPROVED, ConfirmationStatus.EXECUTED):
                return action, "That action has already been approved or executed."

            action.status = ConfirmationStatus.APPROVED
            return action, None

    def mark_executed(self, action_id: str, note: str = "") -> None:
        with self._lock:
            action = self._actions.get(action_id)
            if action is not None:
                action.status = ConfirmationStatus.EXECUTED
                action.execution_note = note

    def cancel(self, action_id: str) -> tuple[PendingAction | None, str | None]:
        """Atomically transition PENDING -> CANCELLED."""
        with self._lock:
            self._expire_stale_locked(time.monotonic())
            action = self._actions.get(action_id)
            if action is None:
                return None, "Confirmation request was not found."
            if action.status == ConfirmationStatus.EXPIRED:
                return action, "That confirmation request had already expired."
            if action.status == ConfirmationStatus.CANCELLED:
                return action, "That confirmation request was already cancelled."
            if action.status in (ConfirmationStatus.APPROVED, ConfirmationStatus.EXECUTED):
                return action, "That action has already been executed and cannot be cancelled."

            action.status = ConfirmationStatus.CANCELLED
            return action, None

    def expire_action_for_testing(self, action_id: str) -> None:
        """Helper allowing deterministic expiration verification in unit tests."""
        with self._lock:
            action = self._actions.get(action_id)
            if action is not None and action.status == ConfirmationStatus.PENDING:
                action.created_monotonic = time.monotonic() - action.ttl_seconds - 1.0
                action.status = ConfirmationStatus.EXPIRED

    def _expire_stale_locked(self, now_mono: float) -> None:
        for action in self._actions.values():
            if (
                action.status == ConfirmationStatus.PENDING
                and (now_mono - action.created_monotonic) >= action.ttl_seconds
            ):
                action.status = ConfirmationStatus.EXPIRED
