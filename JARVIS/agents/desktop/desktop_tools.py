"""Safe Windows application launcher, Spotify controller, folder/file/website opener, and media controls.

All state-changing actions go through the three-level permission manager and
strictly reject arbitrary shell command execution or unsafe URL schemes.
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
from typing import Any, Callable

from agents import BaseAgentPlugin
from agents.desktop.spotify_controller import SpotifyController
from mcp.tool_registry import ToolDefinition
from security.permission_manager import PermissionTier

# Curated allowlist of safe, common Windows desktop applications
APPROVED_WINDOWS_APPS: dict[str, list[str]] = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "paint": ["mspaint.exe"],
    "explorer": ["explorer.exe"],
    "file explorer": ["explorer.exe"],
    "windows explorer": ["explorer.exe"],
    "task manager": ["taskmgr.exe"],
    "settings": ["ms-settings:"],
    "vscode": ["code", "code.cmd"],
    "vs code": ["code", "code.cmd"],
    "visual studio code": ["code", "code.cmd"],
    "chrome": ["chrome.exe"],
    "edge": ["msedge.exe"],
    "firefox": ["firefox.exe"],
    "spotify": ["spotify.exe"],
    "discord": ["discord.exe"],
    "whatsapp": ["whatsapp.exe", "whatsapp:"],
    "chatgpt": ["chatgpt.exe", "openai-chatgpt:"],
    "gemini": ["msedge.exe"],
    "terminal": ["wt.exe"],
    "teams": ["ms-teams.exe", "teams.exe"],
    "slack": ["slack.exe"],
    "outlook": ["outlook.exe", "olk.exe"],
    "notion": ["notion.exe"],
    "obsidian": ["obsidian.exe"],
    "vlc": ["vlc.exe"],
}

# Safe whitelisted desktop app shortcuts (no arbitrary shell or raw key injection)
_SAFE_DESKTOP_SHORTCUTS: dict[str, tuple[int, ...]] = {
    "new_chat": (0x11, 0x10, 0x4F),  # Ctrl + Shift + O (ChatGPT desktop new chat)
    "search": (0x11, 0x4B),          # Ctrl + K (quick search / switcher in VS Code, Discord, ChatGPT)
    "new_tab": (0x11, 0x54),         # Ctrl + T
    "command_palette": (0x11, 0x10, 0x50),  # Ctrl + Shift + P (VS Code)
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
    """Provides safe application launching, real Spotify control, folder/file/URL openers, and media controls."""

    domain = "desktop"

    def __init__(
        self,
        approved_directories: list[Path],
        spotify_controller: SpotifyController | None = None,
        favourite_playlist_provider: Callable[[], str] | None = None,
    ) -> None:
        self._approved_dirs = [p.resolve() for p in approved_directories]
        self.spotify = spotify_controller or SpotifyController()
        self._favourite_playlist_provider = favourite_playlist_provider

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
                description="Launch an approved local desktop application (Level 1 Low Risk; remembered per app after consent).",
                parameters={
                    "app_name": {"type": "string", "required": True, "description": "Application name (e.g., notepad, calculator, spotify, chrome)."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="desktop",
                handler=self.tool_open_application,
            ),
            ToolDefinition(
                name="spotify_control",
                description=(
                    "Control Spotify playback via official Spotify Web API (Spotipy) when connected, "
                    "with automatic verified Windows local media-control fallback. "
                    "Supports: open, play, pause, resume, next, previous, play_song, play_artist, "
                    "play_playlist, play_saved, play_liked, play_favourite, volume_set, volume_up, "
                    "volume_down, mute, select_device, devices, status."
                ),
                parameters={
                    "action": {
                        "type": "string",
                        "required": True,
                        "description": "Spotify action (open, play, pause, resume, next, previous, play_song, play_artist, play_playlist, play_saved, play_liked, play_favourite, volume_set, volume_up, volume_down, mute, select_device, devices, status).",
                    },
                    "query": {"type": "string", "required": False, "description": "Optional song, artist, playlist name, Spotify link, or device name."},
                    "steps": {"type": "integer", "required": False, "description": "Volume step count (1-10) for volume_up/volume_down."},
                    "volume_percent": {"type": "integer", "required": False, "description": "Exact target volume (0-100) for volume_set."},
                    "device": {"type": "string", "required": False, "description": "Optional Spotify Connect device name or ID."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="desktop",
                handler=self.tool_spotify_control,
            ),
            ToolDefinition(
                name="spotify_status",
                description="Inspect current verified Spotify playback status (track, artist, playing/paused, active device).",
                parameters={},
                permission_tier=PermissionTier.READ_ONLY,
                source="desktop",
                handler=self.tool_spotify_status,
            ),
            ToolDefinition(
                name="spotify_devices",
                description="List available Spotify Connect playback devices for the connected Spotify account.",
                parameters={},
                permission_tier=PermissionTier.READ_ONLY,
                source="desktop",
                handler=self.tool_spotify_devices,
            ),
            ToolDefinition(
                name="open_folder",
                description="Open an approved local folder in File Explorer (Level 2 Medium Risk).",
                parameters={
                    "path": {"type": "string", "required": True, "description": "Folder path within approved directories."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="desktop",
                handler=self.tool_open_folder,
            ),
            ToolDefinition(
                name="open_file",
                description="Open a file within approved directories using its default desktop app (Level 2 Medium Risk).",
                parameters={
                    "path": {"type": "string", "required": True, "description": "File path within approved directories."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="desktop",
                handler=self.tool_open_file,
            ),
            ToolDefinition(
                name="open_website",
                description="Open an http:// or https:// website URL in the user's default browser (Level 1 Low Risk). Does not read webpage content; use fetch_webpage to extract content.",
                parameters={
                    "url": {"type": "string", "required": True, "description": "Valid http:// or https:// URL (or public domain name)."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="desktop",
                handler=self.tool_open_website,
            ),
            ToolDefinition(
                name="browser_open_url",
                description="Open an http:// or https:// URL in the user's default web browser (Level 1 Low Risk).",
                parameters={
                    "url": {"type": "string", "required": True, "description": "Valid http:// or https:// URL."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="desktop",
                handler=self.tool_open_website,
            ),
            ToolDefinition(
                name="media_control",
                description="Control system media playback or volume (play, pause, next, previous, volume_up, volume_down, mute).",
                parameters={
                    "action": {"type": "string", "required": True, "description": "Media action name."},
                    "steps": {"type": "integer", "required": False, "description": "Repeat count for volume adjustments (1-10)."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="desktop",
                handler=self.tool_media_control,
            ),
            ToolDefinition(
                name="desktop_window_control",
                description=(
                    "List open Windows desktop windows, focus/switch to a running app (VS Code, File Explorer, "
                    "ChatGPT desktop, Discord, WhatsApp, etc.), or send a safe whitelisted app shortcut."
                ),
                parameters={
                    "action": {"type": "string", "required": False, "description": "'list', 'focus', or 'shortcut'."},
                    "app_name": {"type": "string", "required": False, "description": "Window title or app name to focus."},
                    "shortcut": {"type": "string", "required": False, "description": "Safe shortcut: 'new_chat', 'search', 'new_tab', or 'command_palette'."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="desktop",
                handler=self.tool_desktop_window_control,
            ),
        ]

    def tool_list_installed_apps(self, args: dict[str, Any]) -> dict[str, Any]:
        filter_q = str(args.get("filter") or "").strip().lower()
        discovered: dict[str, str] = {}

        for alias, candidates in APPROVED_WINDOWS_APPS.items():
            for cand in candidates:
                found = shutil.which(cand)
                if found:
                    discovered[alias] = found
                    break

        sp_install = self.spotify.detect_installation()
        if sp_install.installed:
            discovered["spotify"] = sp_install.executable_path or "spotify:"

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

    def tool_open_application(self, args: dict[str, Any]) -> dict[str, Any]:
        app_name = str(args["app_name"]).strip().lower()
        candidates = APPROVED_WINDOWS_APPS.get(app_name)
        if not candidates:
            raise PermissionError(
                f"Application '{app_name}' is not in the approved launcher allowlist. "
                f"Approved names: {', '.join(sorted(APPROVED_WINDOWS_APPS.keys()))}"
            )

        # Dedicated reliable launcher for Spotify (AppData, WindowsApps, or UWP URI)
        if app_name == "spotify":
            install = self.spotify.detect_installation()
            ok, detail = self.spotify.launch_spotify(install)
            return {
                "source_type": "local_system",
                "opened": ok,
                "app_name": "spotify",
                "target": install.executable_path or ("spotify:" if install.method == "uri" else None),
                "detail": detail,
            }

        for cand in candidates:
            if cand.endswith(":") and platform.system() == "Windows":
                os.startfile(cand)  # type: ignore[attr-defined]
                return {"source_type": "local_system", "opened": True, "app_name": app_name, "target": cand}
            resolved = shutil.which(cand)
            if resolved:
                subprocess.Popen([resolved], shell=False)
                return {"source_type": "local_system", "opened": True, "app_name": app_name, "target": resolved}

        # Check common Windows install folders for browsers/editors not on PATH
        if platform.system() == "Windows":
            win_extra = self._find_windows_common_app(app_name)
            if win_extra:
                subprocess.Popen([win_extra], shell=False)
                return {"source_type": "local_system", "opened": True, "app_name": app_name, "target": win_extra}

        return {
            "source_type": "local_system",
            "opened": False,
            "app_name": app_name,
            "detail": f"Approved application '{app_name}' was not found on this machine.",
        }

    @staticmethod
    def _find_windows_common_app(app_name: str) -> str | None:
        pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        extra_paths: dict[str, list[Path]] = {
            "chrome": [
                pf / "Google" / "Chrome" / "Application" / "chrome.exe",
                pf86 / "Google" / "Chrome" / "Application" / "chrome.exe",
                local / "Google" / "Chrome" / "Application" / "chrome.exe",
            ],
            "edge": [
                pf86 / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                pf / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            ],
            "firefox": [
                pf / "Mozilla Firefox" / "firefox.exe",
                pf86 / "Mozilla Firefox" / "firefox.exe",
            ],
            "vscode": [local / "Programs" / "Microsoft VS Code" / "Code.exe"],
            "vs code": [local / "Programs" / "Microsoft VS Code" / "Code.exe"],
            "vlc": [pf / "VideoLAN" / "VLC" / "vlc.exe", pf86 / "VideoLAN" / "VLC" / "vlc.exe"],
        }
        for cand in extra_paths.get(app_name, []):
            if cand.exists() and cand.is_file():
                return str(cand)
        return None

    def tool_spotify_control(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args["action"]).strip().lower()
        query = str(args.get("query") or "").strip()
        steps = int(args.get("steps", 2))
        raw_vol = args.get("volume_percent")
        volume_percent = int(raw_vol) if raw_vol is not None else None
        device = str(args.get("device") or "").strip() or None
        favourite = ""
        if self._favourite_playlist_provider is not None:
            favourite = (self._favourite_playlist_provider() or "").strip()
        return self.spotify.execute(
            action=action,
            query=query,
            steps=steps,
            favourite_playlist=favourite,
            volume_percent=volume_percent,
            device=device,
        )

    def tool_spotify_status(self, _args: dict[str, Any]) -> dict[str, Any]:
        return self.spotify.execute(action="status")

    def tool_spotify_devices(self, _args: dict[str, Any]) -> dict[str, Any]:
        return self.spotify.execute(action="devices")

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
    def validate_and_normalize_web_url(raw_url: str) -> str:
        """Validate http(s) URL, normalize bare public domains, and reject dangerous schemes."""
        cleaned = (raw_url or "").strip()
        if not cleaned:
            raise ValueError("Website URL cannot be empty.")
        if any(ch in cleaned for ch in ("\r", "\n", "\t", "\x00")) or " " in cleaned:
            raise ValueError("Website URL must not contain whitespace or control characters.")

        # Block explicit dangerous schemes before attempting bare-domain normalization
        lowered = cleaned.lower()
        for bad_scheme in ("javascript:", "data:", "file:", "vbscript:", "about:", "blob:", "chrome:", "edge:", "ms-"):
            if lowered.startswith(bad_scheme):
                raise ValueError(f"Blocked unsafe URL scheme in '{cleaned}'. Only http:// and https:// URLs are permitted.")

        if "://" not in cleaned:
            # Allow clean bare domains such as github.com or docs.python.org/3
            if ":" in cleaned.split("/", 1)[0] and not cleaned.split("/", 1)[0].rsplit(":", 1)[-1].isdigit():
                raise ValueError("Only valid http:// or https:// URLs are permitted.")
            host_part = cleaned.split("/", 1)[0].split(":", 1)[0]
            if "." not in host_part:
                raise ValueError("Please provide a valid http:// or https:// URL (e.g., https://github.com).")
            cleaned = f"https://{cleaned}"

        parsed = urllib.parse.urlparse(cleaned)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            raise ValueError("Only valid http:// or https:// URLs are permitted.")
        if parsed.username or parsed.password:
            raise ValueError("Embedded credentials in URLs are not permitted.")
        return cleaned

    @classmethod
    def tool_open_website(cls, args: dict[str, Any]) -> dict[str, Any]:
        normalized_url = cls.validate_and_normalize_web_url(str(args["url"]))
        method = ""
        opened = False
        error_detail = ""

        # On Windows, os.startfile reliably delegates to the user's real default browser
        if platform.system() == "Windows":
            try:
                os.startfile(normalized_url)  # type: ignore[attr-defined]
                opened = True
                method = "windows_default_browser"
            except Exception as exc:
                error_detail = str(exc)

        if not opened:
            try:
                opened = bool(webbrowser.open(normalized_url, new=2))
                if opened:
                    method = "webbrowser"
            except Exception as exc:
                error_detail = str(exc)

        if not opened and platform.system() != "Windows":
            opener = shutil.which("xdg-open") or shutil.which("open")
            if opener:
                try:
                    subprocess.Popen([opener, normalized_url], shell=False)
                    opened = True
                    method = Path(opener).name
                except Exception as exc:
                    error_detail = str(exc)

        return {
            "source_type": "local_system",
            "opened": opened,
            "url": normalized_url,
            "method": method or "none",
            "detail": (
                f"Launched {normalized_url} in your default browser via {method}."
                if opened
                else f"Could not launch a default browser for {normalized_url}" + (f" ({error_detail})." if error_detail else ".")
            ),
        }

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

    def _enumerate_windows(self) -> list[dict[str, Any]]:
        """Enumerate visible top-level desktop windows on Windows via Win32 EnumWindows."""
        if platform.system() != "Windows":
            return []
        windows: list[dict[str, Any]] = []
        try:
            user32 = ctypes.windll.user32
            enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

            def _cb(hwnd: int, _lparam: int) -> bool:
                if not user32.IsWindowVisible(hwnd):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.strip()
                if title:
                    windows.append({"hwnd": int(hwnd), "title": title})
                return True

            user32.EnumWindows(enum_proc(_cb), 0)
        except Exception:
            return []
        return windows[:40]

    def _focus_hwnd(self, hwnd: int) -> bool:
        if platform.system() != "Windows":
            return False
        try:
            user32 = ctypes.windll.user32
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            return bool(user32.SetForegroundWindow(hwnd))
        except Exception:
            return False

    def _send_vk_combo(self, vk_codes: tuple[int, ...]) -> bool:
        if platform.system() != "Windows":
            return False
        try:
            user32 = ctypes.windll.user32
            keyup = 0x0002
            for vk in vk_codes:
                user32.keybd_event(vk, 0, 0, 0)
            for vk in reversed(vk_codes):
                user32.keybd_event(vk, 0, keyup, 0)
            return True
        except Exception:
            return False

    def tool_desktop_window_control(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "focus").strip().lower()
        app_name = str(args.get("app_name") or "").strip()
        shortcut = str(args.get("shortcut") or "").strip().lower()

        if action == "list":
            wins = self._enumerate_windows()
            return {
                "source_type": "local_system",
                "ok": True,
                "action": "list",
                "count": len(wins),
                "windows": wins,
                "detail": (
                    f"Found {len(wins)} open window(s)."
                    if wins
                    else "No desktop windows enumerated (Windows host required)."
                ),
            }

        if not app_name:
            return {"source_type": "local_system", "ok": False, "detail": "Specify which desktop app or window to control."}

        wins = self._enumerate_windows()
        low_target = app_name.lower()
        aliases = {
            "vs code": ("visual studio code", "code"),
            "vscode": ("visual studio code", "code"),
            "file explorer": ("file explorer", "explorer"),
            "explorer": ("file explorer", "explorer"),
            "chatgpt": ("chatgpt",),
            "whatsapp": ("whatsapp",),
            "discord": ("discord",),
        }
        needles = aliases.get(low_target, (low_target,))
        matched = next((w for w in wins if any(n in w["title"].lower() for n in needles)), None)

        if matched is not None:
            focused = self._focus_hwnd(matched["hwnd"])
            if action == "shortcut":
                combo = _SAFE_DESKTOP_SHORTCUTS.get(shortcut)
                if not combo:
                    return {
                        "source_type": "local_system",
                        "ok": False,
                        "detail": f"Unsupported shortcut '{shortcut}'. Allowed: {', '.join(sorted(_SAFE_DESKTOP_SHORTCUTS))}.",
                    }
                sent = self._send_vk_combo(combo)
                return {
                    "source_type": "local_system",
                    "ok": bool(focused and sent),
                    "action": "shortcut",
                    "app_name": app_name,
                    "window_title": matched["title"],
                    "shortcut": shortcut,
                    "detail": f"Triggered '{shortcut}' in {matched['title']}." if (focused and sent) else f"Could not send shortcut to {app_name}.",
                }
            return {
                "source_type": "local_system",
                "ok": focused,
                "action": "focus",
                "focused": focused,
                "app_name": app_name,
                "window_title": matched["title"],
                "detail": f"Brought {matched['title']} to the front." if focused else f"Found {matched['title']}, but Windows blocked focus.",
            }

        # Not currently open: launch if approved
        if low_target in APPROVED_WINDOWS_APPS:
            launch_res = self.tool_open_application({"app_name": low_target})
            return {
                "source_type": "local_system",
                "ok": bool(launch_res.get("opened")),
                "action": "launch",
                "focused": False,
                "app_name": app_name,
                "detail": (
                    f"Launched {app_name}. Ready when you are."
                    if launch_res.get("opened")
                    else str(launch_res.get("detail") or f"Could not launch {app_name}.")
                ),
            }

        return {
            "source_type": "local_system",
            "ok": False,
            "action": action,
            "app_name": app_name,
            "detail": f"Couldn't find an open window or approved app named '{app_name}'.",
        }
