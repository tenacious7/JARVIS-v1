"""Real local Spotify detection, URI deep-linking, and Windows GSMTC playback verification.

Prefers native Windows integration with zero cloud API credentials required:
1. Detects Spotify Desktop (AppData/LocalAppData/WindowsApps/PATH) or UWP `spotify:` handler.
2. Launches Spotify cleanly when needed without `shell=True`.
3. Uses Spotify URI deep links (`spotify:collection:tracks`, `spotify:playlist:<id>`, `spotify:search:<query>`).
4. Uses Windows 10/11 GlobalSystemMediaTransportControls (GSMTC) to target Spotify playback
   directly and VERIFY whether playback actually started (title, artist, Playing/Paused state).
5. Never fabricates playback success or invents playlist names.
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import re
import shutil
import subprocess
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

_SPOTIFY_URL_PLAYLIST_RE = re.compile(
    r"(?:https?://open\.spotify\.com/playlist/|spotify:playlist:)([A-Za-z0-9]+)",
    re.I,
)
_SPOTIFY_URL_TRACK_RE = re.compile(
    r"(?:https?://open\.spotify\.com/track/|spotify:track:)([A-Za-z0-9]+)",
    re.I,
)
_SPOTIFY_URL_ARTIST_RE = re.compile(
    r"(?:https?://open\.spotify\.com/artist/|spotify:artist:)([A-Za-z0-9]+)",
    re.I,
)

_WIN_VOLUME_VK: dict[str, int] = {
    "volume_up": 0xAF,
    "volume_down": 0xAE,
    "mute": 0xAD,
}
_WIN_MEDIA_VK: dict[str, int] = {
    "play": 0xB3,
    "pause": 0xB3,
    "resume": 0xB3,
    "next": 0xB0,
    "previous": 0xB1,
    "stop": 0xB2,
}

# PowerShell WinRT bridge for Windows 10/11 GlobalSystemMediaTransportControls (GSMTC).
# Zero external dependencies; returns JSON describing the active Spotify (or media) session.
_PS_GSMTC_QUERY = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(4000) | Out-Null
    $netTask.Result
}
[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime] | Out-Null
$mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
$sessions = $mgr.GetSessions()
$target = $null
foreach ($s in $sessions) {
    if ($s.SourceAppUserModelId -match 'Spotify') { $target = $s; break }
}
if (-not $target) {
    @{ session_found = $false; is_spotify = $false; verified = $true; playback_status = 'Closed' } | ConvertTo-Json -Compress
    exit 0
}
$info = $target.GetPlaybackInfo()
$statusMap = @{ 0='Closed'; 1='Opened'; 2='Changing'; 3='Stopped'; 4='Playing'; 5='Paused' }
$statusVal = [int]$info.PlaybackStatus
$statusName = if ($statusMap.ContainsKey($statusVal)) { $statusMap[$statusVal] } else { 'Unknown' }
$title = ''; $artist = ''; $album = ''
try {
    $props = Await ($target.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])
    $title = [string]$props.Title
    $artist = [string]$props.Artist
    $album = [string]$props.AlbumTitle
} catch {}
@{
    session_found = $true
    verified = $true
    source_app_id = [string]$target.SourceAppUserModelId
    is_spotify = $true
    playback_status = $statusName
    title = $title
    artist = $artist
    album = $album
} | ConvertTo-Json -Compress
"""

_PS_GSMTC_ACTION_TEMPLATE = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(4000) | Out-Null
    $netTask.Result
}
[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime] | Out-Null
$mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
$sessions = $mgr.GetSessions()
$target = $null
foreach ($s in $sessions) {
    if ($s.SourceAppUserModelId -match 'Spotify') { $target = $s; break }
}
if (-not $target) {
    @{ session_found = $false; is_spotify = $false; invoked = $false } | ConvertTo-Json -Compress
    exit 0
}
$ok = Await ($target.__METHOD__()) ([bool])
@{
    session_found = $true
    invoked = [bool]$ok
    source_app_id = [string]$target.SourceAppUserModelId
    is_spotify = $true
} | ConvertTo-Json -Compress
"""

_PS_SPOTIFY_SHORTCUT_TEMPLATE = r"""
$ErrorActionPreference = 'Stop'
$procs = Get-Process -Name Spotify -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 }
if (-not $procs) {
    @{ focused = $false; sent = $false } | ConvertTo-Json -Compress
    exit 0
}
$wshell = New-Object -ComObject WScript.Shell
$focused = $false
foreach ($p in $procs) {
    if ($wshell.AppActivate($p.Id)) {
        $focused = $true
        break
    }
}
if (-not $focused) {
    $focused = $wshell.AppActivate('Spotify')
}
if ($focused) {
    Start-Sleep -Milliseconds 250
    $wshell.SendKeys('__KEYS__')
    @{ focused = $true; sent = $true } | ConvertTo-Json -Compress
} else {
    @{ focused = $false; sent = $false } | ConvertTo-Json -Compress
}
"""

_GSMTC_METHODS: dict[str, str] = {
    "play": "TryPlayAsync",
    "resume": "TryPlayAsync",
    "pause": "TryPauseAsync",
    "stop": "TryPauseAsync",
    "next": "TrySkipNextAsync",
    "previous": "TrySkipPreviousAsync",
}


@dataclass(frozen=True)
class SpotifyInstallInfo:
    installed: bool
    method: str  # "exe" | "uri" | "none"
    executable_path: str | None = None
    detail: str = ""


@dataclass(frozen=True)
class MediaSessionState:
    verified: bool
    session_found: bool
    is_spotify: bool = False
    source_app_id: str = ""
    playback_status: str = "Unknown"  # Playing | Paused | Stopped | Closed | Unknown
    title: str = ""
    artist: str = ""
    album: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "verified": self.verified,
            "session_found": self.session_found,
            "is_spotify": self.is_spotify,
            "source_app_id": self.source_app_id,
            "playback_status": self.playback_status,
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "detail": self.detail,
        }


class SpotifyController:
    """Manages official Spotify Web API playback with local Windows desktop/GSMTC fallback."""

    def __init__(
        self,
        platform_name: str | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        web_api: Any | None = None,
    ) -> None:
        self._platform = platform_name or platform.system()
        self._sleep = sleep_fn
        self.web_api = web_api

    # ------------------------------------------------------------------
    # Detection & OS Primitives (cleanly overridable/mockable in tests)
    # ------------------------------------------------------------------

    def detect_installation(self) -> SpotifyInstallInfo:
        """Detect Spotify across standard Windows install paths, PATH, and UWP URI handler."""
        candidates: list[Path] = []
        if self._platform == "Windows":
            appdata = os.environ.get("APPDATA", "")
            localappdata = os.environ.get("LOCALAPPDATA", "")
            programfiles = os.environ.get("ProgramFiles", r"C:\Program Files")
            if appdata:
                candidates.append(Path(appdata) / "Spotify" / "Spotify.exe")
            if localappdata:
                candidates.append(Path(localappdata) / "Spotify" / "Spotify.exe")
                candidates.append(Path(localappdata) / "Microsoft" / "WindowsApps" / "Spotify.exe")
            candidates.append(Path(programfiles) / "Spotify" / "Spotify.exe")

            for cand in candidates:
                if cand.exists() and cand.is_file():
                    return SpotifyInstallInfo(
                        installed=True,
                        method="exe",
                        executable_path=str(cand),
                        detail=f"Found Spotify desktop executable at {cand}",
                    )

        which_hit = shutil.which("spotify.exe") or shutil.which("spotify")
        if which_hit:
            return SpotifyInstallInfo(
                installed=True,
                method="exe",
                executable_path=which_hit,
                detail=f"Found Spotify on PATH at {which_hit}",
            )

        if self._platform == "Windows" and self._has_windows_spotify_uri_handler():
            return SpotifyInstallInfo(
                installed=True,
                method="uri",
                executable_path=None,
                detail="Found registered Windows 'spotify:' URI protocol handler (Microsoft Store / UWP).",
            )

        return SpotifyInstallInfo(
            installed=False,
            method="none",
            executable_path=None,
            detail="Spotify installation was not detected in AppData, WindowsApps, PATH, or URI handlers.",
        )

    def _has_windows_spotify_uri_handler(self) -> bool:
        try:
            import winreg  # type: ignore[import-not-found]

            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "spotify"):
                return True
        except Exception:
            return False

    def is_spotify_running(self) -> bool:
        if self._platform == "Windows":
            try:
                proc = subprocess.run(
                    ["tasklist", "/FI", "IMAGENAME eq Spotify.exe", "/NH"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    shell=False,
                )
                return "spotify.exe" in (proc.stdout or "").lower()
            except Exception:
                return False
        return False

    def launch_spotify(self, install: SpotifyInstallInfo) -> tuple[bool, str]:
        if not install.installed:
            return False, install.detail

        try:
            if install.method == "exe" and install.executable_path:
                subprocess.Popen([install.executable_path], shell=False)
                return True, f"Launched Spotify from {install.executable_path}."
            if install.method == "uri" and self._platform == "Windows":
                os.startfile("spotify:")  # type: ignore[attr-defined]
                return True, "Launched Spotify via 'spotify:' protocol handler."
        except Exception as exc:
            return False, f"Failed to launch Spotify: {exc}"
        return False, "No supported launch method available for Spotify on this OS."

    def open_spotify_uri(self, uri: str) -> tuple[bool, str]:
        if not uri.startswith("spotify:"):
            return False, f"Invalid Spotify URI '{uri}'."
        if self._platform == "Windows":
            try:
                os.startfile(uri)  # type: ignore[attr-defined]
                return True, f"Opened Spotify deep link '{uri}'."
            except Exception as exc:
                return False, f"Could not open Spotify URI '{uri}': {exc}"
        opener = shutil.which("xdg-open") or shutil.which("open")
        if opener:
            try:
                subprocess.Popen([opener, uri], shell=False)
                return True, f"Opened Spotify deep link '{uri}'."
            except Exception as exc:
                return False, f"Could not open Spotify URI '{uri}': {exc}"
        return False, "Spotify URI deep-linking requires a desktop URI handler (Windows/macOS/Linux)."

    def query_media_session(self) -> MediaSessionState:
        """Query live Windows GSMTC playback status (never fabricates playback)."""
        if self._platform != "Windows":
            return MediaSessionState(
                verified=False,
                session_found=False,
                detail="Windows GSMTC media-session verification is only available on Windows 10/11.",
            )

        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", _PS_GSMTC_QUERY],
                capture_output=True,
                text=True,
                timeout=6,
                shell=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return MediaSessionState(
                    verified=False,
                    session_found=False,
                    detail=(proc.stderr or "Unable to query Windows media session.").strip()[:200],
                )
            data = json.loads(proc.stdout.strip())
            return MediaSessionState(
                verified=bool(data.get("verified", True)),
                session_found=bool(data.get("session_found", False)),
                is_spotify=bool(data.get("is_spotify", False)),
                source_app_id=str(data.get("source_app_id") or ""),
                playback_status=str(data.get("playback_status") or "Unknown"),
                title=str(data.get("title") or ""),
                artist=str(data.get("artist") or ""),
                album=str(data.get("album") or ""),
            )
        except Exception as exc:
            return MediaSessionState(
                verified=False,
                session_found=False,
                detail=f"Media session check failed: {exc}",
            )

    def trigger_spotify_desktop_shortcut(
        self,
        action: str,
        uri_used: str | None = None,
    ) -> tuple[bool, str]:
        """Focus the Spotify Desktop window on Windows and send its native playback shortcut."""
        if self._platform != "Windows":
            return False, "Desktop shortcut fallback requires Windows."

        key_map = {
            "play": " ",
            "resume": " ",
            "pause": " ",
            "stop": " ",
            "next": "^{RIGHT}",
            "previous": "^{LEFT}",
        }
        keys = key_map.get(action)
        if not keys:
            return False, f"No desktop shortcut mapped for '{action}'."

        # If we just navigated directly to a track/playlist URI, Enter activates focused track/play;
        # Space toggles playback cleanly once loaded.
        if action == "play" and uri_used and uri_used.startswith(("spotify:track:", "spotify:playlist:")):
            keys = "{ENTER}"

        script = _PS_SPOTIFY_SHORTCUT_TEMPLATE.replace("__KEYS__", keys)
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", script],
                capture_output=True,
                text=True,
                timeout=5,
                shell=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout.strip())
                if data.get("sent"):
                    return True, f"Sent Spotify desktop shortcut for '{action}'."
        except Exception:
            pass

        vk = _WIN_MEDIA_VK.get(action)
        if vk is not None:
            try:
                ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
                ctypes.windll.user32.keybd_event(vk, 0, 0x0002, 0)
                return True, f"Sent Windows media key for '{action}'."
            except Exception as exc:
                return False, f"Failed to send media key: {exc}"
        return False, f"Could not focus Spotify window for '{action}'."

    def send_media_session_command(self, action: str) -> tuple[bool, str]:
        """Send a playback command strictly to Spotify's Windows GSMTC session, falling back to Spotify shortcut/media key."""
        if self._platform != "Windows":
            return False, "Windows media-session control is only available on Windows 10/11."

        method = _GSMTC_METHODS.get(action)
        if method:
            script = _PS_GSMTC_ACTION_TEMPLATE.replace("__METHOD__", method)
            try:
                proc = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", script],
                    capture_output=True,
                    text=True,
                    timeout=6,
                    shell=False,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    data = json.loads(proc.stdout.strip())
                    if data.get("is_spotify") and data.get("invoked"):
                        return True, f"Sent '{action}' directly to Spotify media session."
            except Exception:
                pass

        return self.trigger_spotify_desktop_shortcut(action)

    def adjust_volume(self, action: str, steps: int = 2) -> dict[str, Any]:
        steps = max(1, min(10, int(steps)))
        if action not in _WIN_VOLUME_VK:
            raise ValueError(f"Unsupported volume action '{action}'.")
        if self._platform != "Windows":
            return {
                "source_type": "local_system",
                "action": action,
                "executed": False,
                "detail": "System volume keys require a Windows host.",
            }
        vk = _WIN_VOLUME_VK[action]
        repeat = 1 if action == "mute" else steps
        for _ in range(repeat):
            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk, 0, 0x0002, 0)
        return {
            "source_type": "local_system",
            "action": action,
            "executed": True,
            "steps": repeat,
            "detail": f"Sent Windows '{action}' command ({repeat} step(s)).",
        }

    # ------------------------------------------------------------------
    # URI Builder
    # ------------------------------------------------------------------

    @staticmethod
    def build_uri_for_target(action: str, query: str) -> tuple[str | None, str]:
        """Build a supported Spotify deep-link URI without needing Web API tokens."""
        clean = (query or "").strip()
        if action == "play_liked":
            return "spotify:collection:tracks", "Liked Songs"

        if clean:
            m_pl = _SPOTIFY_URL_PLAYLIST_RE.search(clean)
            if m_pl:
                return f"spotify:playlist:{m_pl.group(1)}", f"playlist {m_pl.group(1)}"
            m_tr = _SPOTIFY_URL_TRACK_RE.search(clean)
            if m_tr:
                return f"spotify:track:{m_tr.group(1)}", f"track {m_tr.group(1)}"
            m_ar = _SPOTIFY_URL_ARTIST_RE.search(clean)
            if m_ar:
                return f"spotify:artist:{m_ar.group(1)}", f"artist {m_ar.group(1)}"

            encoded = urllib.parse.quote(clean)
            return f"spotify:search:{encoded}", clean

        return None, ""

    # ------------------------------------------------------------------
    # Unified High-Level Control Entry Point
    # ------------------------------------------------------------------

    def _execute_via_web_api(
        self,
        act: str,
        query: str,
        steps: int,
        volume_percent: int | None,
        device: str | None,
    ) -> dict[str, Any] | None:
        """Attempt the request via official Spotify Web API when connected."""
        api = self.web_api
        if api is None or not api.is_connected():
            return None

        if act == "status":
            return api.get_playback_status()
        if act == "devices":
            return api.list_devices()
        if act == "select_device":
            return api.select_device(device or query, play=False)
        if act == "play_song":
            return api.play_song(query, device=device)
        if act == "play_artist":
            return api.play_artist(query, device=device)
        if act in ("play_playlist", "play_favourite"):
            return api.play_playlist(query, device=device)
        if act in ("play_liked", "play_saved"):
            return api.play_saved_tracks(device=device)
        if act in ("play", "resume"):
            return api.resume(device=device)
        if act in ("pause", "stop"):
            return api.pause(device=device)
        if act in ("next", "previous"):
            return api.skip_track(act, device=device)
        if act in ("volume_set", "volume_up", "volume_down", "mute"):
            return api.set_volume(
                volume_percent=volume_percent,
                action=act,
                steps=steps,
                device=device,
            )
        return None

    @staticmethod
    def _attach_fallback(result: dict[str, Any], web_fallback_reason: str) -> dict[str, Any]:
        if web_fallback_reason:
            result["fallback_used"] = True
            result["web_api_fallback_reason"] = web_fallback_reason
            base_detail = str(result.get("detail") or "").strip()
            note = f"(Local Windows fallback used because: {web_fallback_reason})"
            result["detail"] = f"{base_detail} {note}".strip() if base_detail else note
        return result

    def execute(
        self,
        action: str,
        query: str = "",
        steps: int = 2,
        favourite_playlist: str = "",
        volume_percent: int | None = None,
        device: str | None = None,
    ) -> dict[str, Any]:
        """Execute a verified Spotify playback/device/volume command (Web API first, Windows fallback)."""
        act = (action or "play").strip().lower()
        effective_query = (query or "").strip()

        # Favourite playlist check — never invent a playlist name
        if act == "play_favourite":
            effective_query = effective_query or (favourite_playlist or "").strip()
            if not effective_query:
                return {
                    "source_type": "local_system",
                    "action": act,
                    "installed": self.detect_installation().installed,
                    "opened": False,
                    "playback_started": False,
                    "playback_verified": False,
                    "needs_clarification": True,
                    "clarification_kind": "favourite_playlist",
                    "detail": (
                        "I don't know which playlist is your favourite yet. "
                        "Which playlist name or Spotify playlist link should I remember as your favourite?"
                    ),
                }

        # Web-API-only device commands when Spotify Web API is not connected
        if act in ("devices", "select_device") and (self.web_api is None or not self.web_api.is_connected()):
            return {
                "source_type": "spotify_web_api",
                "ok": False,
                "action": act,
                "playback_started": False,
                "playback_verified": False,
                "detail": "Spotify Web API is not connected. Connect your Spotify account in Settings to list or switch Spotify Connect devices.",
            }

        # Step 0: Official Spotify Web API primary path (when connected)
        web_fallback_reason = ""
        if act != "open":
            api_res = self._execute_via_web_api(
                act=act,
                query=effective_query,
                steps=steps,
                volume_percent=volume_percent,
                device=device,
            )
            # If Spotify Connect reported no active device, auto-launch Spotify desktop and retry Web API once
            if (
                api_res is not None
                and not api_res.get("ok")
                and api_res.get("error_code") == "no_active_device"
                and self._platform == "Windows"
            ):
                local_install = self.detect_installation()
                if local_install.installed and not self.is_spotify_running():
                    launched, _ = self.launch_spotify(local_install)
                    if launched:
                        self._sleep(2.2)
                        retry_res = self._execute_via_web_api(
                            act=act,
                            query=effective_query,
                            steps=steps,
                            volume_percent=volume_percent,
                            device=device,
                        )
                        if retry_res is not None:
                            api_res = retry_res

            if api_res is not None:
                if api_res.get("ok") or not api_res.get("fallback_recommended", False):
                    return api_res
                web_fallback_reason = str(api_res.get("detail") or "Spotify Web API playback unavailable.")
                if act in ("devices", "select_device", "volume_set"):
                    return api_res

        if act == "volume_set":
            return {
                "source_type": "local_system",
                "ok": False,
                "action": "volume_set",
                "executed": False,
                "playback_verified": False,
                "detail": (
                    "Setting an exact Spotify volume percentage requires a connected Spotify Premium Web API session. "
                    "You can connect Spotify in Settings, or use volume up / volume down / mute for local Windows media keys."
                ),
            }

        if act == "play_saved":
            act = "play_liked"

        if act in ("volume_up", "volume_down", "mute"):
            res = self.adjust_volume(act, steps=steps)
            if web_fallback_reason:
                res["fallback_used"] = True
                res["web_api_fallback_reason"] = web_fallback_reason
                res["detail"] = f"{res.get('detail', '')} (Fallback used because: {web_fallback_reason})".strip()
            return res

        install = self.detect_installation()

        if act == "status":
            session = self.query_media_session()
            out: dict[str, Any] = {
                "source_type": "local_system",
                "action": "status",
                "installed": install.installed,
                "install_method": install.method,
                "spotify_running": self.is_spotify_running(),
                "spotify_web_api_connected": bool(self.web_api and self.web_api.is_connected()),
                "playback_verified": session.verified and session.playback_status == "Playing",
                "media_session": session.to_dict(),
            }
            if web_fallback_reason:
                out["fallback_used"] = True
                out["web_api_fallback_reason"] = web_fallback_reason
            return out

        if not install.installed:
            detail_msg = (
                "Spotify does not appear to be installed on this machine. "
                f"({install.detail})"
            )
            if web_fallback_reason:
                detail_msg = f"{web_fallback_reason} Local fallback also unavailable: {detail_msg}"
            return {
                "source_type": "local_system",
                "action": act,
                "installed": False,
                "opened": False,
                "playback_started": False,
                "playback_verified": False,
                "fallback_used": bool(web_fallback_reason),
                "web_api_fallback_reason": web_fallback_reason,
                "detail": detail_msg,
            }

        # Step 1: Ensure Spotify is open
        was_running = self.is_spotify_running()
        opened = was_running
        launch_detail = "Spotify was already running." if was_running else ""
        if not was_running:
            launched_ok, launch_detail = self.launch_spotify(install)
            opened = launched_ok
            if not launched_ok:
                return {
                    "source_type": "local_system",
                    "action": act,
                    "installed": True,
                    "opened": False,
                    "playback_started": False,
                    "playback_verified": False,
                    "detail": launch_detail,
                }
            # Brief wait for Spotify window & Windows media session registration
            self._sleep(1.5)

        if act == "open":
            session = self.query_media_session()
            return {
                "source_type": "local_system",
                "action": "open",
                "installed": True,
                "opened": True,
                "playback_started": session.playback_status == "Playing",
                "playback_verified": session.verified and session.playback_status == "Playing",
                "media_session": session.to_dict(),
                "detail": launch_detail,
            }

        # Step 2: Deep-link navigation if specific content was requested
        uri_opened = False
        uri_used: str | None = None
        target_label = effective_query
        if act in ("play_song", "play_artist", "play_playlist", "play_liked", "play_favourite"):
            uri_used, target_label = self.build_uri_for_target(act, effective_query)
            if uri_used:
                uri_opened, uri_detail = self.open_spotify_uri(uri_used)
                if not uri_opened:
                    return {
                        "source_type": "local_system",
                        "action": act,
                        "installed": True,
                        "opened": opened,
                        "uri_opened": False,
                        "playback_started": False,
                        "playback_verified": False,
                        "detail": uri_detail,
                    }
                # Give Spotify Desktop enough time to render the navigated track/playlist/search view
                self._sleep(1.8)

        # Step 3: Trigger Windows Spotify media session command for playback/transport
        before_state = self.query_media_session()
        cmd_action = act
        if act in ("play_song", "play_artist", "play_playlist", "play_liked", "play_favourite"):
            cmd_action = "play"

        cmd_sent = False
        cmd_detail = ""
        if cmd_action in ("play", "resume") and before_state.verified and before_state.playback_status == "Playing" and not uri_used:
            cmd_sent = True
            cmd_detail = "Spotify is already playing."
        elif cmd_action in ("pause", "stop") and before_state.verified and before_state.playback_status in ("Paused", "Stopped"):
            cmd_sent = True
            cmd_detail = f"Spotify is already {before_state.playback_status.lower()}."
        else:
            cmd_sent, cmd_detail = self.send_media_session_command(cmd_action)
            self._sleep(0.7)

        # Step 4: Verify actual Spotify playback state via Windows GSMTC, retrying with foreground shortcut if needed
        after_state = self.query_media_session()
        is_playing = after_state.verified and after_state.playback_status == "Playing"
        is_paused = after_state.verified and after_state.playback_status in ("Paused", "Stopped")

        if cmd_action in ("play", "resume") and not is_playing and self._platform == "Windows":
            # Retry once by focusing Spotify Desktop and sending Enter/Space play trigger
            retry_ok, retry_detail = self.trigger_spotify_desktop_shortcut("play", uri_used=uri_used)
            if retry_ok:
                cmd_sent = True
                cmd_detail = retry_detail
                self._sleep(0.8)
                after_state = self.query_media_session()
                is_playing = after_state.verified and after_state.playback_status == "Playing"
                if not is_playing and uri_used:
                    # Second gentle fallback: Space toggles play on focused Spotify playlist/track views
                    self.trigger_spotify_desktop_shortcut("resume", uri_used=None)
                    self._sleep(0.7)
                    after_state = self.query_media_session()
                    is_playing = after_state.verified and after_state.playback_status == "Playing"

        if cmd_action in ("next", "previous"):
            track_changed = (
                after_state.verified
                and (
                    after_state.title != before_state.title
                    or after_state.artist != before_state.artist
                )
            )
            if not track_changed and self._platform == "Windows":
                # Retry directly on Spotify window via Ctrl+Right / Ctrl+Left
                retry_ok, retry_detail = self.trigger_spotify_desktop_shortcut(cmd_action)
                if retry_ok:
                    cmd_sent = True
                    cmd_detail = retry_detail
                    self._sleep(0.7)
                    after_state = self.query_media_session()
                    is_playing = after_state.verified and after_state.playback_status == "Playing"
                    track_changed = (
                        after_state.verified
                        and (
                            after_state.title != before_state.title
                            or after_state.artist != before_state.artist
                        )
                    )

            verified_skip = track_changed or (not before_state.title and after_state.verified and is_playing)
            track_desc = (
                f"{after_state.title}" + (f" by {after_state.artist}" if after_state.artist else "")
                if after_state.title
                else ""
            )
            if verified_skip:
                detail = f"Skipped to {track_desc}." if track_desc else f"Skipped to the {cmd_action} track."
            else:
                detail = f"Could not switch to the {cmd_action} track on Spotify."
            return self._attach_fallback(
                {
                    "source_type": "local_system",
                    "action": act,
                    "installed": True,
                    "opened": opened,
                    "command_sent": cmd_sent,
                    "playback_started": is_playing,
                    "playback_verified": bool(verified_skip),
                    "media_session": after_state.to_dict(),
                    "detail": detail,
                },
                web_fallback_reason,
            )

        if cmd_action in ("pause", "stop"):
            verified_ok = is_paused
            detail = (
                "Paused Spotify."
                if verified_ok
                else f"Sent pause command, but Spotify did not confirm paused state (status: {after_state.playback_status})."
            )
            return self._attach_fallback(
                {
                    "source_type": "local_system",
                    "action": act,
                    "installed": True,
                    "opened": opened,
                    "command_sent": cmd_sent,
                    "playback_started": is_playing,
                    "playback_verified": verified_ok,
                    "media_session": after_state.to_dict(),
                    "detail": detail,
                },
                web_fallback_reason,
            )

        # Play / Resume / Content URI verification — NEVER claim playing unless verified!
        track_desc = (
            f"{after_state.title}" + (f" by {after_state.artist}" if after_state.artist else "")
            if after_state.title
            else ""
        )
        if is_playing:
            if track_desc:
                detail = f"Now playing {track_desc} (verified playing)."
            elif target_label:
                detail = f"Now playing {target_label} (verified playing)."
            else:
                detail = "Spotify is now verified playing."
        else:
            if target_label:
                detail = (
                    f"Opened Spotify for '{target_label}', but could not verify that playback started "
                    f"(status: {after_state.playback_status}). Click Play in Spotify if audio did not start."
                )
            else:
                detail = (
                    f"Opened Spotify, but could not verify that audio playback started "
                    f"(status: {after_state.playback_status})."
                )

        return self._attach_fallback(
            {
                "source_type": "local_system",
                "action": act,
                "installed": True,
                "opened": opened,
                "uri_used": uri_used,
                "uri_opened": uri_opened,
                "target": target_label,
                "command_sent": cmd_sent,
                "playback_started": is_playing,
                "playback_verified": is_playing,
                "media_session": after_state.to_dict(),
                "detail": detail,
            },
            web_fallback_reason,
        )
