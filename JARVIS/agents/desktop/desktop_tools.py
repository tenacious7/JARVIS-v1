"""Safe Windows application launcher, folder/file/website opener, and media controls.

All state-changing actions require explicit user confirmation and strictly
reject arbitrary shell command execution or unsafe URL schemes.
"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

from agents import BaseAgentPlugin
from mcp.tool_registry import ToolDefinition
from security.permission_manager import PermissionTier

# Curated allowlist of safe, common Windows desktop applications
APPROVED_WINDOWS_APPS: dict[str, list[str]] = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "paint": ["mspaint.exe"],
    "explorer": ["explorer.exe"],
    "task manager": ["taskmgr.exe"],
    "settings": ["ms-settings:"],
    "vscode": ["code", "code.cmd"],
    "vs code": ["code", "code.cmd"],
    "chrome": ["chrome.exe"],
    "edge": ["msedge.exe"],
    "firefox": ["firefox.exe"],
    "spotify": ["spotify.exe"],
    "discord": ["discord.exe"],
    "vlc": ["vlc.exe"],
}

# Windows virtual-key codes for media & volume control
_WIN_MEDIA_VK: dict[str, int] = {
    "play": 0xB3,       # VK_MEDIA_PLAY_PAUSE
    "pause": 0xB3,      # VK_MEDIA_PLAY_PAUSE
    "play_pause": 0xB3,
    "next": 0xB0,       # VK_MEDIA_NEXT_TRACK
    "previous": 0xB1,   # VK_MEDIA_PREV_TRACK
    "stop": 0xB2,       # VK_MEDIA_STOP
    "volume_up": 0xAF,  # VK_VOLUME_UP
    "volume_down": 0xAE,# VK_VOLUME_DOWN
    "mute": 0xAD,       # VK_VOLUME_MUTE
}


class DesktopAgentPlugin(BaseAgentPlugin):
    """Provides safe application listing/launching, opening folders/files/URLs, and media controls."""

    domain = "desktop"

    def __init__(self, approved_directories: list[Path]) -> None:
        self._approved_dirs = [p.resolve() for p in approved_directories]

    def _is_inside_approved_dirs(self, target: Path) -> bool:
        resolved = target.resolve()
        for base in self._approved_dirs:
            try:
                resolved.relative_to(base)
                return True
            except ValueError:
                continue
        return False

    def get_tools(self) -> list[ToolDefinition]:
        return [
            ToolDefinition(
                name="list_installed_apps",
                description="List discovered installed applications from Start Menu shortcuts and approved launchers.",
                parameters={
                    "filter": {"type": "string", "required": False, "description": "Optional name filter."},
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="desktop",
                handler=self.tool_list_installed_apps,
            ),
            ToolDefinition(
                name="open_application",
                description="Launch an approved local desktop application (requires user confirmation).",
                parameters={
                    "app_name": {"type": "string", "required": True, "description": "Application name (e.g., notepad, calculator, chrome)."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="desktop",
                handler=self.tool_open_application,
            ),
            ToolDefinition(
                name="open_folder",
                description="Open an approved local folder in File Explorer (requires user confirmation).",
                parameters={
                    "path": {"type": "string", "required": True, "description": "Folder path within approved directories."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="desktop",
                handler=self.tool_open_folder,
            ),
            ToolDefinition(
                name="open_file",
                description="Open a file within approved directories using its default desktop app (requires confirmation).",
                parameters={
                    "path": {"type": "string", "required": True, "description": "File path within approved directories."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="desktop",
                handler=self.tool_open_file,
            ),
            ToolDefinition(
                name="open_website",
                description="Open an http:// or https:// website URL in the default browser (requires confirmation).",
                parameters={
                    "url": {"type": "string", "required": True, "description": "Valid http:// or https:// URL."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="desktop",
                handler=self.tool_open_website,
            ),
            ToolDefinition(
                name="media_control",
                description="Control media playback or system volume (play, pause, next, previous, volume_up, volume_down, mute).",
                parameters={
                    "action": {"type": "string", "required": True, "description": "Media action name."},
                    "steps": {"type": "integer", "required": False, "description": "Repeat count for volume adjustments (1-10)."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="desktop",
                handler=self.tool_media_control,
            ),
        ]

    @staticmethod
    def tool_list_installed_apps(args: dict[str, Any]) -> dict[str, Any]:
        filter_q = str(args.get("filter") or "").strip().lower()
        discovered: dict[str, str] = {}

        for alias, candidates in APPROVED_WINDOWS_APPS.items():
            for cand in candidates:
                found = shutil.which(cand)
                if found:
                    discovered[alias] = found
                    break

        if platform.system() == "Windows":
            start_dirs = [
                Path(os.environ.get("ProgramData", "C:\\ProgramData"))
                / "Microsoft"
                / "Windows"
                / "Start Menu"
                / "Programs",
                Path(os.environ.get("APPDATA", ""))
                / "Microsoft"
                / "Windows"
                / "Start Menu"
                / "Programs",
            ]
            for sdir in start_dirs:
                if not sdir.exists():
                    continue
                for lnk in sdir.rglob("*.lnk"):
                    name = lnk.stem
                    if name.lower() not in discovered:
                        discovered[name] = str(lnk)

        items = [
            {"name": name, "target": target}
            for name, target in sorted(discovered.items(), key=lambda x: x[0].lower())
            if not filter_q or filter_q in name.lower()
        ][:40]
        return {
            "source_type": "local_system",
            "count": len(items),
            "approved_aliases": sorted(APPROVED_WINDOWS_APPS.keys()),
            "applications": items,
        }

    @staticmethod
    def tool_open_application(args: dict[str, Any]) -> dict[str, Any]:
        app_name = str(args["app_name"]).strip().lower()
        candidates = APPROVED_WINDOWS_APPS.get(app_name)
        if not candidates:
            raise PermissionError(
                f"Application '{app_name}' is not in the approved launcher allowlist. "
                f"Approved names: {', '.join(sorted(APPROVED_WINDOWS_APPS.keys()))}"
            )

        for cand in candidates:
            if cand.endswith(":") and platform.system() == "Windows":
                os.startfile(cand)  # type: ignore[attr-defined]
                return {"source_type": "local_system", "opened": True, "app_name": app_name, "target": cand}
            resolved = shutil.which(cand)
            if resolved:
                subprocess.Popen([resolved], shell=False)
                return {"source_type": "local_system", "opened": True, "app_name": app_name, "target": resolved}

        return {
            "source_type": "local_system",
            "opened": False,
            "app_name": app_name,
            "detail": f"Approved application '{app_name}' was not found on this machine.",
        }

    def tool_open_folder(self, args: dict[str, Any]) -> dict[str, Any]:
        target = Path(str(args["path"])).expanduser().resolve()
        if not self._is_inside_approved_dirs(target):
            raise PermissionError(f"Access denied: '{target}' is outside Jarvis approved directories.")
        if not target.exists() or not target.is_dir():
            raise FileNotFoundError(f"Folder does not exist: {target}")

        if platform.system() == "Windows":
            os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            opener = shutil.which("xdg-open") or shutil.which("open")
            if opener:
                subprocess.Popen([opener, str(target)], shell=False)
        return {"source_type": "local_system", "opened": True, "path": str(target)}

    def tool_open_file(self, args: dict[str, Any]) -> dict[str, Any]:
        target = Path(str(args["path"])).expanduser().resolve()
        if not self._is_inside_approved_dirs(target):
            raise PermissionError(f"Access denied: '{target}' is outside Jarvis approved directories.")
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"File does not exist: {target}")

        if platform.system() == "Windows":
            os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            opener = shutil.which("xdg-open") or shutil.which("open")
            if opener:
                subprocess.Popen([opener, str(target)], shell=False)
        return {"source_type": "local_system", "opened": True, "path": str(target)}

    @staticmethod
    def tool_open_website(args: dict[str, Any]) -> dict[str, Any]:
        raw_url = str(args["url"]).strip()
        parsed = urllib.parse.urlparse(raw_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Only valid http:// or https:// URLs are permitted.")
        opened = webbrowser.open(raw_url)
        return {"source_type": "local_system", "opened": bool(opened), "url": raw_url}

    @staticmethod
    def tool_media_control(args: dict[str, Any]) -> dict[str, Any]:
        action = str(args["action"]).strip().lower()
        steps = max(1, min(10, int(args.get("steps", 1))))
        if action not in _WIN_MEDIA_VK:
            raise ValueError(
                f"Unsupported media action '{action}'. Allowed: {', '.join(sorted(_WIN_MEDIA_VK.keys()))}"
            )

        if platform.system() != "Windows":
            return {
                "source_type": "local_system",
                "executed": False,
                "action": action,
                "detail": "Hardware media keys are implemented for Windows hosts.",
            }

        vk_code = _WIN_MEDIA_VK[action]
        repeat = steps if action in ("volume_up", "volume_down") else 1
        keyeventf_keyup = 0x0002
        for _ in range(repeat):
            ctypes.windll.user32.keybd_event(vk_code, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk_code, 0, keyeventf_keyup, 0)
        return {
            "source_type": "local_system",
            "executed": True,
            "action": action,
            "steps": repeat,
        }
