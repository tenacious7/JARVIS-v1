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
if (-not $target) { $target = $mgr.GetCurrentSession() }
if (-not $target) {
    @{ session_found = $false; verified = $true; playback_status = 'Closed' } | ConvertTo-Json -Compress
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
    is_spotify = ($target.SourceAppUserModelId -match 'Spotify')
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
if (-not $target) { $target = $mgr.GetCurrentSession() }
if (-not $target) {
    @{ session_found = $false; invoked = $false } | ConvertTo-Json -Compress
    exit 0
}
$ok = Await ($target.__METHOD__()) ([bool])
@{
    session_found = $true
    invoked = [bool]$ok
    source_app_id = [string]$target.SourceAppUserModelId
    is_spotify = ($target.SourceAppUserModelId -match 'Spotify')
} | ConvertTo-Json -Compress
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
    """Manages local Spotify detection, launching, URI navigation, and verified playback."""

    def __init__(
        self,
        platform_name: str | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._platform = platform_name or platform.system()
        self._sleep = sleep_fn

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

    def send_media_session_command(self, action: str) -> tuple[bool, str]:
        """Send a playback command through Windows GSMTC, falling back to media key if needed."""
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
                    if data.get("invoked"):
                        return True, f"Sent '{action}' directly to Windows media session ({data.get('source_app_id')})."
            except Exception:
                pass

        # Fallback to Windows virtual media key
        vk = _WIN_MEDIA_VK.get(action)
        if vk is not None:
            try:
                ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
                ctypes.windll.user32.keybd_event(vk, 0, 0x0002, 0)
                return True, f"Sent Windows media key for '{action}'."
            except Exception as exc:
                return False, f"Failed to send Windows media key: {exc}"

        return False, f"Unsupported media-session command '{action}'."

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

    def execute(
        self,
        action: str,
        query: str = "",
        steps: int = 2,
        favourite_playlist: str = "",
    ) -> dict[str, Any]:
        """Execute a verified Spotify or volume control request and return honest status."""
        act = (action or "play").strip().lower()

        if act in ("volume_up", "volume_down", "mute"):
            return self.adjust_volume(act, steps=steps)

        install = self.detect_installation()

        if act == "status":
            session = self.query_media_session()
            return {
                "source_type": "local_system",
                "action": "status",
                "installed": install.installed,
                "install_method": install.method,
                "spotify_running": self.is_spotify_running(),
                "playback_verified": session.verified and session.playback_status == "Playing",
                "media_session": session.to_dict(),
            }

        if not install.installed:
            return {
                "source_type": "local_system",
                "action": act,
                "installed": False,
                "opened": False,
                "playback_started": False,
                "playback_verified": False,
                "detail": (
                    "Spotify does not appear to be installed on this machine. "
                    f"({install.detail})"
                ),
            }

        # Favourite playlist check — never invent a playlist name or claim Spotify account access
        effective_query = (query or "").strip()
        if act == "play_favourite":
            effective_query = effective_query or (favourite_playlist or "").strip()
            if not effective_query:
                return {
                    "source_type": "local_system",
                    "action": act,
                    "installed": True,
                    "opened": False,
                    "playback_started": False,
                    "playback_verified": False,
                    "needs_clarification": True,
                    "clarification_kind": "favourite_playlist",
                    "detail": (
                        "I don't know which playlist is your favourite yet, and Jarvis does not "
                        "have authenticated Spotify account access to guess your library. "
                        "Which playlist name or Spotify playlist link should I remember as your favourite?"
                    ),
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
                self._sleep(0.8)

        # Step 3: Trigger Windows media session command for playback/transport
        before_state = self.query_media_session()
        cmd_action = act
        if act in ("play_song", "play_artist", "play_playlist", "play_liked", "play_favourite"):
            cmd_action = "play"

        # Avoid toggling off if user asked to play/resume and Spotify is ALREADY verified Playing
        # (except when navigating to a new search/playlist URI).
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
            self._sleep(0.6)

        # Step 4: Verify actual playback state via Windows GSMTC
        after_state = self.query_media_session()
        is_playing = after_state.verified and after_state.playback_status == "Playing"
        is_paused = after_state.verified and after_state.playback_status in ("Paused", "Stopped")

        if cmd_action in ("pause", "stop"):
            verified_ok = is_paused
            detail = (
                f"Verified Spotify playback is now {after_state.playback_status.lower()}."
                if verified_ok
                else f"Sent pause command ({cmd_detail}), but playback state could not be verified as paused (current state: {after_state.playback_status})."
            )
            return {
                "source_type": "local_system",
                "action": act,
                "installed": True,
                "opened": opened,
                "command_sent": cmd_sent,
                "playback_started": is_playing,
                "playback_verified": verified_ok,
                "media_session": after_state.to_dict(),
                "detail": detail,
            }

        if cmd_action in ("next", "previous"):
            track_changed = (
                after_state.verified
                and (
                    after_state.title != before_state.title
                    or after_state.artist != before_state.artist
                )
            )
            now_playing_text = (
                f" Now playing: {after_state.title}" + (f" by {after_state.artist}" if after_state.artist else "")
                if after_state.title
                else ""
            )
            detail = (
                f"Skipped to the {'next' if cmd_action == 'next' else 'previous'} track.{now_playing_text}"
                if (track_changed or is_playing)
                else f"Sent '{cmd_action}' track command ({cmd_detail}), but Windows did not confirm a track change yet."
            )
            return {
                "source_type": "local_system",
                "action": act,
                "installed": True,
                "opened": opened,
                "command_sent": cmd_sent,
                "playback_started": is_playing,
                "playback_verified": bool(track_changed or is_playing),
                "media_session": after_state.to_dict(),
                "detail": detail,
            }

        # Play / Resume / Content URI verification — NEVER claim playing unless verified!
        track_desc = (
            f"{after_state.title}" + (f" by {after_state.artist}" if after_state.artist else "")
            if after_state.title
            else ""
        )
        if is_playing:
            if uri_used and uri_used.startswith("spotify:search:"):
                detail = (
                    f"Opened Spotify search for '{target_label}'. "
                    f"Spotify is currently playing{f': {track_desc}' if track_desc else ''}. "
                    "(Note: Spotify search URIs open results in the app; if a different track was already queued, click the desired match in Spotify.)"
                )
            elif target_label:
                detail = (
                    f"Spotify is open and verified playing"
                    f"{f': {track_desc}' if track_desc else ''} (requested: {target_label})."
                )
            else:
                detail = f"Spotify is open and verified playing{f': {track_desc}' if track_desc else ''}."
        else:
            if uri_used:
                detail = (
                    f"Spotify opened and navigated to '{uri_used}' for '{target_label}', "
                    f"but playback is NOT verified as Playing (status: {after_state.playback_status}). "
                    "Spotify's local URI handler opens the view without always auto-starting audio — "
                    "click Play in Spotify if audio did not start."
                )
            else:
                detail = (
                    f"Spotify is open ({launch_detail}), and a play command was sent ({cmd_detail}), "
                    f"but Windows could not verify that audio playback started (status: {after_state.playback_status}). "
                    "Make sure a track is queued in Spotify and an audio output device is active."
                )

        return {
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
        }
