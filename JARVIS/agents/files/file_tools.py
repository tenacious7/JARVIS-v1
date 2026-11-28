"""Confined, safe file operations inside explicitly approved directories.

Enforces strict Path.resolve() + prefix boundary containment so Jarvis never
grants unrestricted filesystem access or falls vulnerable to path traversal.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agents import BaseAgentPlugin
from mcp.tool_registry import ToolDefinition
from security.permission_manager import PermissionTier

_SUPPORTED_TEXT_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".txt", ".md", ".json", ".yaml", ".yml", ".csv", ".log",
        ".py", ".js", ".ts", ".html", ".css", ".ini", ".toml", ".xml",
    }
)
_MAX_READ_BYTES = 64 * 1024  # 64 KB cap to keep LLM context lightweight


class FileAgentPlugin(BaseAgentPlugin):
    """Provides safe, directory-confined file listing, searching, reading, creating, renaming, and deleting."""

    domain = "files"

    def __init__(self, approved_directories: list[Path], default_workspace: Path) -> None:
        self._default_workspace = default_workspace.resolve()
        self._default_workspace.mkdir(parents=True, exist_ok=True)
        self._approved_dirs = [p.resolve() for p in approved_directories]
        if self._default_workspace not in self._approved_dirs:
            self._approved_dirs.insert(0, self._default_workspace)

    def _resolve_confined(self, raw_path: str | None) -> Path:
        if not raw_path or not str(raw_path).strip():
            return self._default_workspace

        candidate = Path(str(raw_path).strip()).expanduser()
        resolved = (
            candidate.resolve()
            if candidate.is_absolute()
            else (self._default_workspace / candidate).resolve()
        )

        for base in self._approved_dirs:
            try:
                resolved.relative_to(base)
                return resolved
            except ValueError:
                continue

        allowed_text = ", ".join(str(b) for b in self._approved_dirs)
        raise PermissionError(
            f"Access denied: '{resolved}' is outside approved directories ({allowed_text})."
        )

    def get_tools(self) -> list[ToolDefinition]:
        return [
            ToolDefinition(
                name="list_files",
                description="List files and subdirectories inside an approved Jarvis workspace folder.",
                parameters={
                    "path": {"type": "string", "required": False, "description": "Relative or approved folder path."},
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="files",
                handler=self.tool_list_files,
            ),
            ToolDefinition(
                name="search_files",
                description="Search for files matching a name pattern inside approved directories.",
                parameters={
                    "query": {"type": "string", "required": True, "description": "Filename substring or glob pattern."},
                    "path": {"type": "string", "required": False, "description": "Optional starting folder inside approved dirs."},
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="files",
                handler=self.tool_search_files,
            ),
            ToolDefinition(
                name="read_text_file",
                description="Read a supported plain-text file (up to 64 KB) inside approved directories.",
                parameters={
                    "path": {"type": "string", "required": True, "description": "Path to a text file inside approved dirs."},
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="files",
                handler=self.tool_read_text_file,
            ),
            ToolDefinition(
                name="create_text_file",
                description="Create a new text file in an approved directory (requires explicit user confirmation).",
                parameters={
                    "path": {"type": "string", "required": True, "description": "Target file path inside approved dirs."},
                    "content": {"type": "string", "required": True, "description": "UTF-8 text content to write."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="files",
                handler=self.tool_create_text_file,
            ),
            ToolDefinition(
                name="rename_file",
                description="Rename a file inside an approved directory (requires explicit user confirmation).",
                parameters={
                    "path": {"type": "string", "required": True, "description": "Existing file path."},
                    "new_name": {"type": "string", "required": True, "description": "New filename (no directory separators)."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="files",
                handler=self.tool_rename_file,
            ),
            ToolDefinition(
                name="move_file",
                description="Move a file to another location inside approved directories (Level 2 Medium Risk).",
                parameters={
                    "path": {"type": "string", "required": True, "description": "Existing source file path."},
                    "destination_path": {"type": "string", "required": True, "description": "Destination file or folder path inside approved dirs."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="files",
                handler=self.tool_move_file,
            ),
            ToolDefinition(
                name="delete_file",
                description="Permanently delete a single file inside an approved directory (Level 3 High Risk — always confirmed).",
                parameters={
                    "path": {"type": "string", "required": True, "description": "Existing file path to delete."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="files",
                handler=self.tool_delete_file,
            ),
        ]

    def tool_list_files(self, args: dict[str, Any]) -> dict[str, Any]:
        folder = self._resolve_confined(args.get("path"))
        if not folder.exists() or not folder.is_dir():
            raise FileNotFoundError(f"Directory not found: {folder}")

        entries: list[dict[str, Any]] = []
        for item in sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:60]:
            entries.append(
                {
                    "name": item.name,
                    "type": "directory" if item.is_dir() else "file",
                    "size_bytes": item.stat().st_size if item.is_file() else 0,
                }
            )
        return {
            "source_type": "local_system",
            "directory": str(folder),
            "count": len(entries),
            "entries": entries,
        }

    def tool_search_files(self, args: dict[str, Any]) -> dict[str, Any]:
        folder = self._resolve_confined(args.get("path"))
        query = str(args["query"]).strip().lower()
        if not query:
            raise ValueError("Search query cannot be empty.")

        matches: list[dict[str, Any]] = []
        for item in folder.rglob("*"):
            if len(matches) >= 40:
                break
            if query in item.name.lower():
                matches.append(
                    {
                        "name": item.name,
                        "path": str(item),
                        "type": "directory" if item.is_dir() else "file",
                    }
                )
        return {
            "source_type": "local_system",
            "base_directory": str(folder),
            "query": query,
            "count": len(matches),
            "matches": matches,
        }

    def tool_read_text_file(self, args: dict[str, Any]) -> dict[str, Any]:
        target = self._resolve_confined(args["path"])
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"File not found: {target}")
        if target.suffix.lower() not in _SUPPORTED_TEXT_EXTENSIONS:
            raise ValueError(
                f"Unsupported file extension '{target.suffix}'. Supported text formats: "
                f"{', '.join(sorted(_SUPPORTED_TEXT_EXTENSIONS))}"
            )
        raw = target.read_bytes()
        truncated = len(raw) > _MAX_READ_BYTES
        content = raw[:_MAX_READ_BYTES].decode("utf-8", errors="replace")
        return {
            "source_type": "local_system",
            "path": str(target),
            "truncated": truncated,
            "content": content,
        }

    def tool_create_text_file(self, args: dict[str, Any]) -> dict[str, Any]:
        target = self._resolve_confined(args["path"])
        if target.suffix.lower() not in _SUPPORTED_TEXT_EXTENSIONS:
            raise ValueError(f"Refusing to create unsupported file type '{target.suffix}'.")
        target.parent.mkdir(parents=True, exist_ok=True)
        content = str(args["content"])
        target.write_text(content, encoding="utf-8")
        return {
            "source_type": "local_system",
            "created": True,
            "path": str(target),
            "bytes_written": len(content.encode("utf-8")),
        }

    def tool_rename_file(self, args: dict[str, Any]) -> dict[str, Any]:
        source = self._resolve_confined(args["path"])
        if not source.exists() or not source.is_file():
            raise FileNotFoundError(f"Source file not found: {source}")

        new_name = str(args["new_name"]).strip()
        if not new_name or "/" in new_name or "\\" in new_name or ".." in new_name:
            raise ValueError("new_name must be a plain filename without path separators.")

        dest = self._resolve_confined(str(source.parent / new_name))
        if dest.exists():
            raise FileExistsError(f"Destination file already exists: {dest}")

        source.rename(dest)
        return {
            "source_type": "local_system",
            "renamed": True,
            "old_path": str(source),
            "new_path": str(dest),
        }

    def tool_move_file(self, args: dict[str, Any]) -> dict[str, Any]:
        source = self._resolve_confined(args["path"])
        if not source.exists() or not source.is_file():
            raise FileNotFoundError(f"Source file not found: {source}")

        dest_raw = self._resolve_confined(args["destination_path"])
        dest = (dest_raw / source.name) if dest_raw.is_dir() else dest_raw
        dest = self._resolve_confined(str(dest))
        if dest.exists():
            raise FileExistsError(f"Destination already exists: {dest}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        source.rename(dest)
        return {
            "source_type": "local_system",
            "moved": True,
            "old_path": str(source),
            "new_path": str(dest),
        }

    def tool_delete_file(self, args: dict[str, Any]) -> dict[str, Any]:
        target = self._resolve_confined(args["path"])
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"File not found: {target}")
        target.unlink()
        return {
            "source_type": "local_system",
            "deleted": True,
            "path": str(target),
        }
