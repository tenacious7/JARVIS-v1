"""YAML configuration loader and local model selection persistence.

Uses PyYAML (`yaml.safe_load`) when installed, with a clean stdlib subset
parser fallback for Jarvis's structured YAML files so diagnostics and unit
tests run reliably even before installing third-party dependencies.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None  # type: ignore


def _parse_scalar(raw: str) -> Any:
    text = raw.strip()
    if not text or text in ("null", "Null", "NULL", "~"):
        return None
    if text in ("true", "True", "TRUE"):
        return True
    if text in ("false", "False", "FALSE"):
        return False
    if (text.startswith('"') and text.endswith('"')) or (
        text.startswith("'") and text.endswith("'")
    ):
        return text[1:-1]
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        pass
    return text


def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            return line[:idx]
    return line


def _fallback_yaml_load(text: str) -> dict[str, Any]:
    """Minimal indentation-aware YAML parser for flat/nested dicts and string lists."""
    root: dict[str, Any] = {}
    stack: list[tuple[int, Any]] = [(-1, root)]

    lines = text.splitlines()
    for i, raw_line in enumerate(lines):
        cleaned = _strip_comment(raw_line).rstrip()
        if not cleaned.strip():
            continue

        indent = len(cleaned) - len(cleaned.lstrip(" "))
        stripped = cleaned.lstrip(" ")

        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()

        container = stack[-1][1]

        if stripped.startswith("- "):
            item_val = _parse_scalar(stripped[2:])
            if isinstance(container, list):
                container.append(item_val)
            continue

        if ":" in stripped:
            key, rest = stripped.split(":", 1)
            key = key.strip()
            value_str = rest.strip()
            if value_str:
                if isinstance(container, dict):
                    container[key] = _parse_scalar(value_str)
            else:
                # Look ahead to see if nested block is a list or dict
                next_is_list = False
                for look_ahead in lines[i + 1 :]:
                    la_clean = _strip_comment(look_ahead).rstrip()
                    if not la_clean.strip():
                        continue
                    la_indent = len(la_clean) - len(la_clean.lstrip(" "))
                    if la_indent > indent and la_clean.lstrip(" ").startswith("- "):
                        next_is_list = True
                    break

                child: Any = [] if next_is_list else {}
                if isinstance(container, dict):
                    container[key] = child
                    stack.append((indent, child))

    return root


@dataclass(frozen=True)
class JarvisConfig:
    project_root: Path
    settings: dict[str, Any]
    models: dict[str, Any]
    voice: dict[str, Any]
    permissions: dict[str, Any]


class ConfigLoader:
    """Loads Jarvis YAML configuration files and persists user-selected model name."""

    def __init__(self, project_root: Path | str) -> None:
        self.project_root = Path(project_root).resolve()
        self.config_dir = self.project_root / "config"

    def load_yaml(self, filename: str) -> dict[str, Any]:
        path = self.config_dir / filename
        if not path.exists():
            raise FileNotFoundError(f"Required config file not found: {path}")
        raw_text = path.read_text(encoding="utf-8")
        if yaml is not None:
            loaded = yaml.safe_load(raw_text)
            return dict(loaded) if isinstance(loaded, dict) else {}
        return _fallback_yaml_load(raw_text)

    def load_all(self) -> JarvisConfig:
        return JarvisConfig(
            project_root=self.project_root,
            settings=self.load_yaml("settings.yaml"),
            models=self.load_yaml("models.yaml"),
            voice=self.load_yaml("voice.yaml"),
            permissions=self.load_yaml("permissions.yaml"),
        )

    def resolve_path(self, relative_or_absolute: str) -> Path:
        candidate = Path(relative_or_absolute)
        if candidate.is_absolute():
            return candidate
        return (self.project_root / candidate).resolve()

    def load_selected_model(self, relative_path: str) -> str | None:
        path = self.resolve_path(relative_path)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            model = data.get("selected_model")
            return str(model).strip() if model else None
        except (OSError, json.JSONDecodeError):
            return None

    def save_selected_model(self, relative_path: str, model_name: str) -> None:
        path = self.resolve_path(relative_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"selected_model": model_name}
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
