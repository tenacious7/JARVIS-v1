"""Input and argument validation before any tool executes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_SAFE_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_SHELL_INJECTION_PATTERNS = (
    re.compile(r"(?:^|\s)(?:&&|\|\||;|\|)\s*\w+"),
    re.compile(r"\$\([^)]+\)"),
    re.compile(r"`[^`]+`"),
)


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    error: str | None = None


class ActionValidator:
    """Validates tool identifiers and structured arguments before execution."""

    def __init__(self, max_arg_length: int = 2048) -> None:
        self._max_arg_length = max_arg_length

    def validate_tool_name(self, tool_name: str) -> ValidationResult:
        if not isinstance(tool_name, str) or not _SAFE_TOOL_NAME_RE.match(tool_name):
            return ValidationResult(
                valid=False,
                error=f"Invalid tool name '{tool_name}'. Must match ^[a-z][a-z0-9_]{{1,63}}$.",
            )
        return ValidationResult(valid=True)

    def validate_arguments(
        self,
        arguments: dict[str, Any],
        parameter_schema: dict[str, dict[str, Any]],
    ) -> ValidationResult:
        """Validate argument keys, types, required flags, and safe string bounds."""
        if not isinstance(arguments, dict):
            return ValidationResult(valid=False, error="Tool arguments must be a dictionary.")

        # Reject unexpected keys
        for key in arguments:
            if key not in parameter_schema:
                return ValidationResult(
                    valid=False,
                    error=f"Unexpected argument '{key}'.",
                )

        # Verify required fields and value types
        for param_name, spec in parameter_schema.items():
            required = bool(spec.get("required", False))
            if required and param_name not in arguments:
                return ValidationResult(
                    valid=False,
                    error=f"Missing required argument '{param_name}'.",
                )

            if param_name not in arguments:
                continue

            value = arguments[param_name]
            expected_type = spec.get("type", "string")
            if not self._matches_type(value, expected_type):
                return ValidationResult(
                    valid=False,
                    error=(
                        f"Argument '{param_name}' expected type '{expected_type}', "
                        f"got '{type(value).__name__}'."
                    ),
                )

            if isinstance(value, str):
                if len(value) > self._max_arg_length:
                    return ValidationResult(
                        valid=False,
                        error=f"Argument '{param_name}' exceeds max length ({self._max_arg_length}).",
                    )
                for pattern in _SHELL_INJECTION_PATTERNS:
                    if pattern.search(value):
                        return ValidationResult(
                            valid=False,
                            error=f"Argument '{param_name}' contains disallowed shell metacharacters.",
                        )

        return ValidationResult(valid=True)

    @staticmethod
    def _matches_type(value: Any, expected_type: str) -> bool:
        if expected_type == "string":
            return isinstance(value, str)
        if expected_type == "integer":
            return isinstance(value, int) and not isinstance(value, bool)
        if expected_type == "number":
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        if expected_type == "boolean":
            return isinstance(value, bool)
        if expected_type == "list":
            return isinstance(value, list)
        if expected_type == "object":
            return isinstance(value, dict)
        return False
