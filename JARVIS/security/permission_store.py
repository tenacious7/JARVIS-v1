"""Persistent SQLite-backed store for scoped user permissions and audit history.

Stores narrowly scoped Level 1 (low risk) and optional Level 2 (medium risk)
approvals across messages, conversations, application restarts, and OS reboots.
Strictly refuses to store blanket or Level 3 (high risk) approvals.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from memory.database import LocalDatabase


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).isoformat()


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


@dataclass(frozen=True)
class GrantedPermission:
    id: int
    tool_name: str
    scope_key: str
    scope_label: str
    risk_level: str
    arguments: dict[str, Any]
    created_at: str
    expires_at: str | None
    last_used_at: str | None
    revoked_at: str | None

    @property
    def is_expired(self) -> bool:
        exp = _parse_iso(self.expires_at)
        return exp is not None and _utc_now() >= exp

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None and not self.is_expired


@dataclass(frozen=True)
class PermissionAuditEntry:
    id: int
    timestamp: str
    action_type: str
    tool_name: str
    scope_key: str
    risk_level: str
    pending_action_id: str
    detail: str


class PermissionStore:
    """Persistent CRUD, expiration, revocation, and audit history for permissions."""

    def __init__(self, database: LocalDatabase) -> None:
        self._db = database
        self._db.connect()

    def grant_permission(
        self,
        tool_name: str,
        scope_key: str,
        scope_label: str,
        risk_level: str,
        arguments: dict[str, Any] | None = None,
        expires_in_hours: float | None = None,
        pending_action_id: str = "",
    ) -> GrantedPermission:
        """Persist a narrowly scoped permission. Never persists high-risk actions."""
        normalized_risk = str(risk_level).strip().lower()
        if normalized_risk not in ("low", "medium"):
            raise ValueError(
                f"Refusing to persist permission with risk level '{risk_level}'. "
                "High-risk and forbidden actions can never be permanently remembered."
            )

        clean_tool = str(tool_name).strip()
        clean_scope = str(scope_key).strip()
        if not clean_tool or not clean_scope:
            raise ValueError("tool_name and scope_key are required to store a permission.")

        now = _utc_now()
        now_iso = _utc_iso(now)
        expires_iso: str | None = None
        if expires_in_hours is not None and expires_in_hours > 0:
            expires_iso = _utc_iso(now + timedelta(hours=float(expires_in_hours)))
        elif normalized_risk == "medium":
            # Medium-risk remembered permissions always expire automatically (24h default)
            expires_iso = _utc_iso(now + timedelta(hours=24.0))

        args_json = json.dumps(arguments or {}, ensure_ascii=False)
        self._db.execute(
            """
            INSERT INTO granted_permissions (
                tool_name, scope_key, scope_label, risk_level,
                arguments_json, created_at, expires_at, last_used_at, revoked_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)
            ON CONFLICT(tool_name, scope_key) DO UPDATE SET
                scope_label = excluded.scope_label,
                risk_level = excluded.risk_level,
                arguments_json = excluded.arguments_json,
                created_at = excluded.created_at,
                expires_at = excluded.expires_at,
                last_used_at = excluded.last_used_at,
                revoked_at = NULL
            """,
            (
                clean_tool,
                clean_scope,
                str(scope_label or clean_scope),
                normalized_risk,
                args_json,
                now_iso,
                expires_iso,
                now_iso,
            ),
        )
        self.record_audit(
            action_type="granted",
            tool_name=clean_tool,
            scope_key=clean_scope,
            risk_level=normalized_risk,
            pending_action_id=pending_action_id,
            detail=f"Remembered scoped permission: {scope_label}"
            + (f" (expires {expires_iso})" if expires_iso else " (persistent until revoked)"),
        )
        row = self._db.fetchone(
            "SELECT * FROM granted_permissions WHERE tool_name = ? AND scope_key = ?",
            (clean_tool, clean_scope),
        )
        assert row is not None
        return self._row_to_permission(row)

    def lookup_active(self, tool_name: str, scope_key: str) -> GrantedPermission | None:
        """Return an active, non-revoked, non-expired permission for (tool, scope)."""
        row = self._db.fetchone(
            """
            SELECT * FROM granted_permissions
            WHERE tool_name = ? AND scope_key = ? AND revoked_at IS NULL
            """,
            (tool_name, scope_key),
        )
        if row is None:
            return None

        perm = self._row_to_permission(row)
        if perm.is_expired:
            now_iso = _utc_iso()
            self._db.execute(
                "UPDATE granted_permissions SET revoked_at = ? WHERE id = ?",
                (now_iso, perm.id),
            )
            self.record_audit(
                action_type="expired",
                tool_name=perm.tool_name,
                scope_key=perm.scope_key,
                risk_level=perm.risk_level,
                detail="Remembered permission expired and was deactivated.",
            )
            return None

        return perm

    def mark_used(self, permission_id: int, tool_name: str, scope_key: str, risk_level: str) -> None:
        now_iso = _utc_iso()
        self._db.execute(
            "UPDATE granted_permissions SET last_used_at = ? WHERE id = ?",
            (now_iso, permission_id),
        )
        self.record_audit(
            action_type="used",
            tool_name=tool_name,
            scope_key=scope_key,
            risk_level=risk_level,
            detail="Executed automatically using remembered scoped permission.",
        )

    def list_permissions(self, include_revoked: bool = False) -> list[GrantedPermission]:
        if include_revoked:
            rows = self._db.fetchall(
                "SELECT * FROM granted_permissions ORDER BY created_at DESC, id DESC"
            )
        else:
            rows = self._db.fetchall(
                "SELECT * FROM granted_permissions WHERE revoked_at IS NULL ORDER BY created_at DESC, id DESC"
            )

        results: list[GrantedPermission] = []
        now_iso = _utc_iso()
        for row in rows:
            perm = self._row_to_permission(row)
            if not include_revoked and perm.is_expired:
                self._db.execute(
                    "UPDATE granted_permissions SET revoked_at = ? WHERE id = ?",
                    (now_iso, perm.id),
                )
                continue
            results.append(perm)
        return results

    def revoke_permission(self, permission_id: int) -> bool:
        row = self._db.fetchone(
            "SELECT * FROM granted_permissions WHERE id = ? AND revoked_at IS NULL",
            (permission_id,),
        )
        if row is None:
            return False
        now_iso = _utc_iso()
        self._db.execute(
            "UPDATE granted_permissions SET revoked_at = ? WHERE id = ?",
            (now_iso, permission_id),
        )
        self.record_audit(
            action_type="revoked",
            tool_name=str(row["tool_name"]),
            scope_key=str(row["scope_key"]),
            risk_level=str(row["risk_level"]),
            detail=f"User revoked permission '{row['scope_label']}'.",
        )
        return True

    def clear_permissions(self) -> int:
        active_rows = self._db.fetchall(
            "SELECT id, tool_name, scope_key, risk_level FROM granted_permissions WHERE revoked_at IS NULL"
        )
        if not active_rows:
            return 0
        now_iso = _utc_iso()
        self._db.execute(
            "UPDATE granted_permissions SET revoked_at = ? WHERE revoked_at IS NULL",
            (now_iso,),
        )
        self.record_audit(
            action_type="cleared",
            tool_name="*",
            scope_key="*",
            risk_level="all",
            detail=f"User cleared {len(active_rows)} remembered permission(s).",
        )
        return len(active_rows)

    def record_audit(
        self,
        action_type: str,
        tool_name: str,
        scope_key: str = "",
        risk_level: str = "",
        pending_action_id: str = "",
        detail: str = "",
    ) -> None:
        self._db.execute(
            """
            INSERT INTO permission_audit_log (
                timestamp, action_type, tool_name, scope_key,
                risk_level, pending_action_id, detail
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _utc_iso(),
                str(action_type),
                str(tool_name),
                str(scope_key),
                str(risk_level),
                str(pending_action_id),
                str(detail),
            ),
        )

    def list_audit_log(self, limit: int = 50) -> list[PermissionAuditEntry]:
        rows = self._db.fetchall(
            "SELECT * FROM permission_audit_log ORDER BY id DESC LIMIT ?",
            (max(1, min(200, int(limit))),),
        )
        return [
            PermissionAuditEntry(
                id=int(r["id"]),
                timestamp=str(r["timestamp"]),
                action_type=str(r["action_type"]),
                tool_name=str(r["tool_name"]),
                scope_key=str(r["scope_key"] or ""),
                risk_level=str(r["risk_level"] or ""),
                pending_action_id=str(r["pending_action_id"] or ""),
                detail=str(r["detail"] or ""),
            )
            for r in rows
        ]

    @staticmethod
    def _row_to_permission(row: Any) -> GrantedPermission:
        try:
            args = json.loads(row["arguments_json"] or "{}")
            if not isinstance(args, dict):
                args = {}
        except json.JSONDecodeError:
            args = {}
        return GrantedPermission(
            id=int(row["id"]),
            tool_name=str(row["tool_name"]),
            scope_key=str(row["scope_key"]),
            scope_label=str(row["scope_label"]),
            risk_level=str(row["risk_level"]),
            arguments=args,
            created_at=str(row["created_at"]),
            expires_at=row["expires_at"],
            last_used_at=row["last_used_at"],
            revoked_at=row["revoked_at"],
        )
