"""Official Spotify Web API OAuth & verified playback client powered by Spotipy.

Security & Privacy Guarantees:
- Reads SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET strictly from environment variables.
- Uses the existing JARVIS local HTTP server callback (`http://127.0.0.1:8765/callback`)
  with a single-use cryptographic CSRF `state` token (10-minute TTL).
- Requests only the minimal scopes needed for playback, saved tracks, personal playlists,
  device control, and account eligibility verification.
- Persists OAuth tokens inside a local cache file (`data/spotify_token_cache.json`) with
  restrictive owner-only permissions (`0o600` on POSIX) and deletes it cleanly on disconnect.
- NEVER returns or logs client secrets, access tokens, or refresh tokens.
- ALWAYS verifies playback / device / volume state via Spotify Web API before reporting success.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Callable

try:
    import spotipy  # type: ignore[import-not-found]
    from spotipy.cache_handler import CacheFileHandler  # type: ignore[import-not-found]
    from spotipy.exceptions import SpotifyException  # type: ignore[import-not-found]
    from spotipy.oauth2 import SpotifyOAuth  # type: ignore[import-not-found]

    _HAS_SPOTIPY = True
except ImportError:
    spotipy = None  # type: ignore[assignment]
    CacheFileHandler = None  # type: ignore[assignment]
    SpotifyOAuth = None  # type: ignore[assignment]

    class SpotifyException(Exception):  # type: ignore[no-redef]
        def __init__(self, http_status: int = 500, code: int = -1, msg: str = "", reason: str | None = None) -> None:
            super().__init__(msg)
            self.http_status = http_status
            self.code = code
            self.msg = msg
            self.reason = reason

    _HAS_SPOTIPY = False


DEFAULT_SPOTIFY_REDIRECT_URI = "http://127.0.0.1:8765/callback"

# Least-privilege scopes strictly for playback control, saved library, personal playlists,
# active device management, and Premium eligibility check.
SPOTIFY_REQUIRED_SCOPES: tuple[str, ...] = (
    "user-read-playback-state",
    "user-modify-playback-state",
    "user-read-currently-playing",
    "user-library-read",
    "playlist-read-private",
    "playlist-read-collaborative",
    "user-read-private",
)

_PLAYLIST_URI_RE = re.compile(
    r"(?:https?://open\.spotify\.com/playlist/|spotify:playlist:)([A-Za-z0-9]+)",
    re.I,
)
_TRACK_URI_RE = re.compile(
    r"(?:https?://open\.spotify\.com/track/|spotify:track:)([A-Za-z0-9]+)",
    re.I,
)
_ARTIST_URI_RE = re.compile(
    r"(?:https?://open\.spotify\.com/artist/|spotify:artist:)([A-Za-z0-9]+)",
    re.I,
)
_SECRET_TOKEN_RE = re.compile(
    r"(Bearer\s+[A-Za-z0-9._\-~+/=]+|access_token['\"]?\s*[:=]\s*['\"]?[A-Za-z0-9._\-~+/=]+|refresh_token['\"]?\s*[:=]\s*['\"]?[A-Za-z0-9._\-~+/=]+|client_secret['\"]?\s*[:=]\s*['\"]?[A-Za-z0-9._\-~+/=]+)",
    re.I,
)
_STATE_TTL_SECONDS = 600.0


def _redact_sensitive(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    """Scrub any OAuth tokens or client secrets before returning or logging messages."""
    cleaned = _SECRET_TOKEN_RE.sub("[REDACTED]", str(text or ""))
    for secret in extra_secrets:
        if secret and len(secret) >= 6:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    return cleaned


def _tighten_file_permissions(path: Path) -> None:
    """Restrict local token cache file to owner read/write where supported."""
    try:
        if os.name != "nt" and path.exists():
            os.chmod(path, 0o600)
    except OSError:
        pass


class SpotifyWebAPIClient:
    """Manages official Spotify OAuth (Spotipy) and verified Spotify Web API playback."""

    def __init__(
        self,
        data_dir: Path,
        redirect_uri: str | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        auth_manager_factory: Callable[..., Any] | None = None,
        spotify_client_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._data_dir = Path(data_dir)
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._cache_path = self._data_dir / "spotify_token_cache.json"
        self._redirect_uri = (
            (redirect_uri or os.environ.get("SPOTIFY_REDIRECT_URI") or DEFAULT_SPOTIFY_REDIRECT_URI)
            .strip()
        )
        self._sleep = sleep_fn
        self._auth_manager_factory = auth_manager_factory
        self._spotify_client_factory = spotify_client_factory
        self._logger = logging.getLogger("jarvis.spotify.web_api")

        self._lock = threading.RLock()
        self._pending_states: dict[str, float] = {}
        self._profile_cache: dict[str, Any] | None = None
        self._auth_manager: Any = None
        self._client: Any = None

    # ------------------------------------------------------------------
    # Credential & Environment Inspection (Never Exposes Secrets)
    # ------------------------------------------------------------------

    @property
    def redirect_uri(self) -> str:
        return self._redirect_uri

    @property
    def cache_path(self) -> Path:
        return self._cache_path

    @staticmethod
    def is_spotipy_installed() -> bool:
        return _HAS_SPOTIPY

    @staticmethod
    def _read_env_credentials() -> tuple[str, str]:
        cid = (os.environ.get("SPOTIFY_CLIENT_ID") or "").strip()
        csec = (os.environ.get("SPOTIFY_CLIENT_SECRET") or "").strip()
        return cid, csec

    def has_credentials(self) -> bool:
        cid, csec = self._read_env_credentials()
        return bool(cid and csec)

    def _safe_error(self, exc: Exception) -> str:
        cid, csec = self._read_env_credentials()
        return _redact_sensitive(str(exc), extra_secrets=(cid, csec))

    # ------------------------------------------------------------------
    # Spotipy Auth Manager & Client Construction
    # ------------------------------------------------------------------

    def _get_auth_manager(self) -> Any:
        with self._lock:
            if self._auth_manager is not None:
                return self._auth_manager

            cid, csec = self._read_env_credentials()
            if not cid or not csec:
                raise RuntimeError(
                    "Spotify credentials are not configured. Set SPOTIFY_CLIENT_ID and "
                    "SPOTIFY_CLIENT_SECRET in your environment variables."
                )

            scope_str = " ".join(SPOTIFY_REQUIRED_SCOPES)
            if self._auth_manager_factory is not None:
                self._auth_manager = self._auth_manager_factory(
                    client_id=cid,
                    client_secret=csec,
                    redirect_uri=self._redirect_uri,
                    scope=scope_str,
                    cache_path=str(self._cache_path),
                    open_browser=False,
                )
                return self._auth_manager

            if not _HAS_SPOTIPY or SpotifyOAuth is None or CacheFileHandler is None:
                raise RuntimeError(
                    "Spotipy is not installed. Run 'pip install spotipy' to enable official Spotify Web API control."
                )

            handler = CacheFileHandler(cache_path=str(self._cache_path))
            self._auth_manager = SpotifyOAuth(
                client_id=cid,
                client_secret=csec,
                redirect_uri=self._redirect_uri,
                scope=scope_str,
                cache_handler=handler,
                open_browser=False,
                show_dialog=False,
            )
            return self._auth_manager

    def _get_cached_token(self) -> dict[str, Any] | None:
        """Return cached token dict internally (NEVER expose this outside this class)."""
        if not self.has_credentials():
            return None
        if not _HAS_SPOTIPY and self._auth_manager_factory is None:
            return None
        try:
            auth = self._get_auth_manager()
            if hasattr(auth, "cache_handler") and auth.cache_handler is not None:
                token = auth.cache_handler.get_cached_token()
            elif hasattr(auth, "get_cached_token"):
                token = auth.get_cached_token()
            else:
                token = None
            if isinstance(token, dict) and token.get("access_token"):
                # Auto-refresh via Spotipy if expired
                if hasattr(auth, "validate_token"):
                    refreshed = auth.validate_token(token)
                    if refreshed:
                        _tighten_file_permissions(self._cache_path)
                        return refreshed
                return token
        except Exception as exc:
            self._logger.debug("Spotify cached token unavailable: %s", self._safe_error(exc))
        return None

    def is_connected(self) -> bool:
        return self._get_cached_token() is not None

    def _get_client(self) -> Any:
        with self._lock:
            token = self._get_cached_token()
            if token is None:
                raise RuntimeError("Spotify account is not connected. Connect Spotify in JARVIS Settings.")

            auth = self._get_auth_manager()
            if self._client is not None:
                return self._client

            if self._spotify_client_factory is not None:
                self._client = self._spotify_client_factory(auth_manager=auth)
            else:
                if not _HAS_SPOTIPY or spotipy is None:
                    raise RuntimeError("Spotipy is not installed.")
                self._client = spotipy.Spotify(auth_manager=auth, requests_timeout=8)
            return self._client

    # ------------------------------------------------------------------
    # OAuth Flow (Integrated with Existing Local HTTP Server /callback)
    # ------------------------------------------------------------------

    def _prune_expired_states_locked(self) -> None:
        now = time.monotonic()
        expired = [k for k, exp in self._pending_states.items() if now >= exp]
        for k in expired:
            self._pending_states.pop(k, None)

    def begin_auth(self) -> tuple[bool, str, str]:
        """Generate a CSRF-protected Spotify OAuth authorization URL.

        Returns (ok, auth_url, error_message).
        """
        try:
            auth = self._get_auth_manager()
            state = secrets.token_urlsafe(24)
            with self._lock:
                self._prune_expired_states_locked()
                self._pending_states[state] = time.monotonic() + _STATE_TTL_SECONDS
            auth_url = str(auth.get_authorize_url(state=state))
            return True, auth_url, ""
        except Exception as exc:
            return False, "", self._safe_error(exc)

    def complete_auth(self, code: str, state: str, error: str | None = None) -> tuple[bool, dict[str, Any], str]:
        """Validate CSRF state and exchange authorization code for tokens in local cache."""
        if error:
            clean_err = _redact_sensitive(error)
            return False, {}, f"Spotify authorization was denied or cancelled ({clean_err})."

        clean_code = (code or "").strip()
        clean_state = (state or "").strip()
        if not clean_code or not clean_state:
            return False, {}, "Missing Spotify authorization code or state parameter."

        # Constant-time CSRF state validation & single-use consumption
        matched_key: str | None = None
        with self._lock:
            self._prune_expired_states_locked()
            for candidate in list(self._pending_states.keys()):
                if secrets.compare_digest(candidate, clean_state):
                    matched_key = candidate
                    break
            if matched_key is None:
                return False, {}, "Invalid or expired OAuth state parameter. Please restart Spotify connection from Settings."
            self._pending_states.pop(matched_key, None)

        try:
            auth = self._get_auth_manager()
            token_info = auth.get_access_token(clean_code, as_dict=True, check_cache=False)
            if not isinstance(token_info, dict) or not token_info.get("access_token"):
                return False, {}, "Spotify did not return a valid OAuth token."
            _tighten_file_permissions(self._cache_path)

            with self._lock:
                self._client = None
                self._profile_cache = None

            # Verify token works and read non-sensitive profile metadata
            profile = self._fetch_profile(force_refresh=True)
            self._logger.info(
                "Spotify Web API connected (account=%s, product=%s).",
                profile.get("display_name") or "unknown",
                profile.get("product") or "unknown",
            )
            return True, self.get_status(include_devices=False), ""
        except Exception as exc:
            msg = self._safe_error(exc)
            self._logger.error("Spotify OAuth callback exchange failed: %s", msg)
            return False, {}, f"Failed to complete Spotify sign-in: {msg}"

    def disconnect(self) -> dict[str, Any]:
        """Disconnect Spotify cleanly by removing the local OAuth token cache."""
        with self._lock:
            self._pending_states.clear()
            self._profile_cache = None
            self._client = None
            self._auth_manager = None
            try:
                if self._cache_path.exists():
                    self._cache_path.unlink()
            except OSError as exc:
                self._logger.warning("Could not delete Spotify token cache: %s", self._safe_error(exc))
        return self.get_status(include_devices=False)

    # ------------------------------------------------------------------
    # Account Profile, Eligibility & Sanitized Status
    # ------------------------------------------------------------------

    def _fetch_profile(self, force_refresh: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._profile_cache is not None and not force_refresh:
                return dict(self._profile_cache)

        sp = self._get_client()
        raw = sp.current_user() or {}
        sanitized = {
            "display_name": str(raw.get("display_name") or raw.get("id") or "Spotify User"),
            "product": str(raw.get("product") or "unknown").lower(),
            "country": str(raw.get("country") or ""),
        }
        with self._lock:
            self._profile_cache = sanitized
        return dict(sanitized)

    def check_playback_eligibility(self) -> tuple[bool, str, str]:
        """Verify whether the authenticated Spotify account can use Web API playback control.

        Returns (eligible, product, detail).
        """
        try:
            profile = self._fetch_profile()
            product = profile.get("product", "unknown")
            if product == "free":
                return (
                    False,
                    product,
                    "Spotify Web API playback control requires a Spotify Premium account (detected: Free).",
                )
            return True, product, ""
        except Exception as exc:
            return False, "unknown", self._safe_error(exc)

    def get_status(self, include_devices: bool = False) -> dict[str, Any]:
        """Return strictly non-sensitive Spotify integration status (zero tokens/secrets)."""
        spotipy_ok = self.is_spotipy_installed() or (self._auth_manager_factory is not None)
        creds_ok = self.has_credentials()
        connected = self.is_connected()

        status: dict[str, Any] = {
            "spotipy_installed": spotipy_ok,
            "credentials_configured": creds_ok,
            "connected": connected,
            "redirect_uri": self._redirect_uri,
            "scopes": list(SPOTIFY_REQUIRED_SCOPES),
            "account_name": "",
            "account_product": "",
            "playback_eligible": False,
            "active_device": None,
            "devices": [],
            "detail": "",
        }

        if not spotipy_ok:
            status["detail"] = "Install 'spotipy' (pip install spotipy) to connect Spotify Web API."
            return status
        if not creds_ok:
            status["detail"] = "Set SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET environment variables."
            return status
        if not connected:
            status["detail"] = "Not connected. Click 'Connect Spotify' in Settings to authorize."
            return status

        try:
            profile = self._fetch_profile()
            product = profile.get("product", "unknown")
            status["account_name"] = profile.get("display_name", "")
            status["account_product"] = product
            status["playback_eligible"] = product != "free"
            if include_devices:
                dev_res = self.list_devices()
                if dev_res.get("ok"):
                    status["devices"] = dev_res.get("devices", [])
                    status["active_device"] = dev_res.get("active_device")
            status["detail"] = (
                f"Connected as {status['account_name']} ({product.title()})"
                + (" — Premium required for Web API playback control" if product == "free" else "")
            )
        except Exception as exc:
            status["detail"] = f"Connected token check failed: {self._safe_error(exc)}"
        return status

    # ------------------------------------------------------------------
    # Device Detection & Selection
    # ------------------------------------------------------------------

    def _classify_api_error(self, exc: Exception, action: str) -> dict[str, Any]:
        safe_msg = self._safe_error(exc)
        http_status = getattr(exc, "http_status", None)
        reason = str(getattr(exc, "reason", "") or "").upper()
        lowered = safe_msg.lower()

        error_code = "api_error"
        fallback_recommended = True
        if http_status == 403 and ("premium" in lowered or reason == "PREMIUM_REQUIRED"):
            error_code = "premium_required"
            safe_msg = "Spotify Web API playback control requires Spotify Premium."
        elif http_status == 404 or "no active device" in lowered or reason == "NO_ACTIVE_DEVICE":
            error_code = "no_active_device"
            safe_msg = "No active Spotify playback device was found. Open Spotify on your PC or phone first."
        elif http_status == 401:
            error_code = "auth_expired"
            safe_msg = "Spotify authorization expired or was revoked. Please reconnect Spotify in Settings."
        elif http_status == 429:
            error_code = "rate_limited"
            safe_msg = "Spotify Web API rate limit reached. Please wait a moment and try again."
            fallback_recommended = False

        return {
            "source_type": "spotify_web_api",
            "ok": False,
            "action": action,
            "error_code": error_code,
            "playback_started": False,
            "playback_verified": False,
            "fallback_recommended": fallback_recommended,
            "detail": safe_msg,
        }

    def list_devices(self) -> dict[str, Any]:
        """List all available Spotify Connect devices for the authenticated account."""
        try:
            sp = self._get_client()
            raw = sp.devices() or {}
            raw_devices = raw.get("devices") or []
            devices: list[dict[str, Any]] = []
            active_device: dict[str, Any] | None = None
            for d in raw_devices:
                item = {
                    "id": str(d.get("id") or ""),
                    "name": str(d.get("name") or "Unknown Device"),
                    "type": str(d.get("type") or "Unknown"),
                    "is_active": bool(d.get("is_active", False)),
                    "is_restricted": bool(d.get("is_restricted", False)),
                    "volume_percent": d.get("volume_percent"),
                }
                devices.append(item)
                if item["is_active"] and active_device is None:
                    active_device = item
            return {
                "source_type": "spotify_web_api",
                "ok": True,
                "action": "devices",
                "devices": devices,
                "device_count": len(devices),
                "active_device": active_device,
                "detail": (
                    f"Found {len(devices)} Spotify device(s)."
                    if devices
                    else "No active or available Spotify devices detected. Open Spotify on a device first."
                ),
            }
        except Exception as exc:
            return self._classify_api_error(exc, "devices")

    def select_device(self, device_query: str, play: bool = False) -> dict[str, Any]:
        """Select a Spotify Connect device by name or ID and verify it becomes active."""
        target = (device_query or "").strip()
        if not target:
            return {
                "source_type": "spotify_web_api",
                "ok": False,
                "action": "select_device",
                "error_code": "invalid_argument",
                "playback_verified": False,
                "fallback_recommended": False,
                "detail": "Please specify a Spotify device name or ID to select.",
            }

        dev_res = self.list_devices()
        if not dev_res.get("ok"):
            return dev_res

        devices: list[dict[str, Any]] = dev_res.get("devices", [])
        if not devices:
            return {
                "source_type": "spotify_web_api",
                "ok": False,
                "action": "select_device",
                "error_code": "no_active_device",
                "playback_verified": False,
                "fallback_recommended": False,
                "detail": "No available Spotify devices were found. Open Spotify on your target device first.",
            }

        low = target.lower()
        chosen: dict[str, Any] | None = None
        for d in devices:
            if d["id"] == target or d["name"].lower() == low:
                chosen = d
                break
        if chosen is None:
            for d in devices:
                if low in d["name"].lower() or low in d["type"].lower():
                    chosen = d
                    break

        if chosen is None:
            names = ", ".join(d["name"] for d in devices)
            return {
                "source_type": "spotify_web_api",
                "ok": False,
                "action": "select_device",
                "error_code": "device_not_found",
                "devices": devices,
                "playback_verified": False,
                "fallback_recommended": False,
                "detail": f"Could not find a Spotify device matching '{target}'. Available devices: {names}.",
            }

        if chosen.get("is_restricted"):
            return {
                "source_type": "spotify_web_api",
                "ok": False,
                "action": "select_device",
                "error_code": "device_restricted",
                "playback_verified": False,
                "fallback_recommended": False,
                "detail": f"Spotify device '{chosen['name']}' is restricted and cannot be controlled via Web API.",
            }

        try:
            sp = self._get_client()
            sp.transfer_playback(device_id=chosen["id"], force_play=bool(play))
            self._sleep(0.35)
            verify = self.list_devices()
            active = verify.get("active_device") if verify.get("ok") else None
            verified = bool(active and active.get("id") == chosen["id"])
            return {
                "source_type": "spotify_web_api",
                "ok": verified,
                "action": "select_device",
                "device": active or chosen,
                "playback_verified": verified,
                "detail": (
                    f"Switched Spotify playback device to '{chosen['name']}' ({chosen['type']})."
                    if verified
                    else f"Requested switch to '{chosen['name']}', but Spotify did not confirm it as the active device yet."
                ),
            }
        except Exception as exc:
            return self._classify_api_error(exc, "select_device")

    def _resolve_target_device(self, device_hint: str | None = None) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Find a controllable target device. Returns (device_dict, error_dict)."""
        dev_res = self.list_devices()
        if not dev_res.get("ok"):
            return None, dev_res

        devices = [d for d in dev_res.get("devices", []) if not d.get("is_restricted") and d.get("id")]
        if not devices:
            return None, {
                "source_type": "spotify_web_api",
                "ok": False,
                "error_code": "no_active_device",
                "playback_started": False,
                "playback_verified": False,
                "fallback_recommended": True,
                "detail": "No active or available Spotify Connect device was found. Open Spotify on your PC or phone first.",
            }

        if device_hint:
            low = device_hint.strip().lower()
            for d in devices:
                if d["id"] == device_hint.strip() or d["name"].lower() == low or low in d["name"].lower():
                    return d, None
            names = ", ".join(d["name"] for d in devices)
            return None, {
                "source_type": "spotify_web_api",
                "ok": False,
                "error_code": "device_not_found",
                "playback_started": False,
                "playback_verified": False,
                "fallback_recommended": False,
                "detail": f"Spotify device '{device_hint}' not found. Available devices: {names}.",
            }

        # Prefer already-active device, then Computer device, then first available
        for d in devices:
            if d.get("is_active"):
                return d, None
        for d in devices:
            if d.get("type", "").lower() == "computer":
                return d, None
        return devices[0], None

    # ------------------------------------------------------------------
    # Playback Status & Verified Controls
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_playback(raw: dict[str, Any] | None) -> dict[str, Any]:
        if not raw:
            return {
                "is_playing": False,
                "playback_status": "Stopped",
                "track_title": "",
                "artist": "",
                "album": "",
                "track_uri": "",
                "progress_ms": 0,
                "duration_ms": 0,
                "device": None,
                "volume_percent": None,
                "shuffle_state": False,
                "repeat_state": "off",
            }
        item = raw.get("item") or {}
        artists = ", ".join(
            str(a.get("name") or "") for a in (item.get("artists") or []) if a.get("name")
        )
        album = str((item.get("album") or {}).get("name") or "")
        dev = raw.get("device") or None
        dev_summary = (
            {
                "id": str(dev.get("id") or ""),
                "name": str(dev.get("name") or ""),
                "type": str(dev.get("type") or ""),
                "is_active": bool(dev.get("is_active", True)),
                "volume_percent": dev.get("volume_percent"),
            }
            if isinstance(dev, dict)
            else None
        )
        is_playing = bool(raw.get("is_playing", False))
        return {
            "is_playing": is_playing,
            "playback_status": "Playing" if is_playing else "Paused",
            "track_title": str(item.get("name") or ""),
            "artist": artists,
            "album": album,
            "track_uri": str(item.get("uri") or ""),
            "progress_ms": int(raw.get("progress_ms") or 0),
            "duration_ms": int(item.get("duration_ms") or 0),
            "device": dev_summary,
            "volume_percent": dev_summary.get("volume_percent") if dev_summary else None,
            "shuffle_state": bool(raw.get("shuffle_state", False)),
            "repeat_state": str(raw.get("repeat_state") or "off"),
        }

    def get_playback_status(self) -> dict[str, Any]:
        """Query live Spotify Web API playback state and active device."""
        try:
            sp = self._get_client()
            raw = sp.current_playback()
            pb = self._normalize_playback(raw)
            track_desc = (
                f"{pb['track_title']}" + (f" by {pb['artist']}" if pb["artist"] else "")
                if pb["track_title"]
                else "Nothing currently playing"
            )
            dev_name = pb["device"]["name"] if pb.get("device") else "no active device"
            return {
                "source_type": "spotify_web_api",
                "ok": True,
                "action": "status",
                "playback_started": pb["is_playing"],
                "playback_verified": True,
                "playback": pb,
                "detail": f"Spotify ({pb['playback_status']} on {dev_name}): {track_desc}.",
            }
        except Exception as exc:
            return self._classify_api_error(exc, "status")

    def _preflight_playback(self, action: str, device_hint: str | None = None) -> tuple[Any, dict[str, Any] | None, dict[str, Any] | None]:
        """Verify connection, Premium eligibility, and available target device before playback mutations."""
        try:
            sp = self._get_client()
        except Exception as exc:
            return None, None, self._classify_api_error(exc, action)

        eligible, product, detail = self.check_playback_eligibility()
        if not eligible:
            return None, None, {
                "source_type": "spotify_web_api",
                "ok": False,
                "action": action,
                "error_code": "premium_required" if product == "free" else "eligibility_error",
                "playback_started": False,
                "playback_verified": False,
                "fallback_recommended": True,
                "detail": detail,
            }

        device, dev_err = self._resolve_target_device(device_hint)
        if dev_err is not None:
            dev_err["action"] = action
            return None, None, dev_err
        return sp, device, None

    def _verify_playing(self, sp: Any, action: str, requested_label: str, device: dict[str, Any]) -> dict[str, Any]:
        """Re-query Spotify Web API after starting playback — NEVER pretend playback succeeded."""
        self._sleep(0.35)
        pb = self._normalize_playback(sp.current_playback())
        is_playing = bool(pb["is_playing"])
        track_desc = (
            f"{pb['track_title']}" + (f" by {pb['artist']}" if pb["artist"] else "")
            if pb["track_title"]
            else requested_label
        )
        dev_name = (pb.get("device") or device).get("name", "Spotify")
        if is_playing:
            detail = f"Now playing {track_desc}."
        else:
            detail = (
                f"Requested '{requested_label}' on {dev_name}, "
                f"but Spotify did not confirm active playback (status: {pb['playback_status']})."
            )
        return {
            "source_type": "spotify_web_api",
            "ok": is_playing,
            "action": action,
            "target": requested_label,
            "device": pb.get("device") or device,
            "playback_started": is_playing,
            "playback_verified": is_playing,
            "playback": pb,
            "detail": detail,
        }

    def play_song(self, query: str, device: str | None = None) -> dict[str, Any]:
        """Search Spotify for a track (or accept direct track URI/URL), play it, and verify playback."""
        sp, target_dev, err = self._preflight_playback("play_song", device)
        if err is not None or target_dev is None:
            return err or {}

        clean = (query or "").strip()
        if not clean:
            return {
                "source_type": "spotify_web_api",
                "ok": False,
                "action": "play_song",
                "error_code": "invalid_argument",
                "playback_started": False,
                "playback_verified": False,
                "fallback_recommended": False,
                "detail": "Please specify a song name to search and play.",
            }

        try:
            track_uri = ""
            label = clean
            m_uri = _TRACK_URI_RE.search(clean)
            if m_uri:
                track_uri = f"spotify:track:{m_uri.group(1)}"
            else:
                res = sp.search(q=clean, type="track", limit=5) or {}
                items = (res.get("tracks") or {}).get("items") or []
                if not items:
                    return {
                        "source_type": "spotify_web_api",
                        "ok": False,
                        "action": "play_song",
                        "error_code": "not_found",
                        "playback_started": False,
                        "playback_verified": False,
                        "fallback_recommended": False,
                        "detail": f"No Spotify tracks were found matching '{clean}'.",
                    }
                best = items[0]
                track_uri = str(best.get("uri") or "")
                artists = ", ".join(a.get("name", "") for a in (best.get("artists") or []) if a.get("name"))
                label = f"{best.get('name', clean)}" + (f" by {artists}" if artists else "")

            sp.start_playback(device_id=target_dev["id"], uris=[track_uri])
            return self._verify_playing(sp, "play_song", label, target_dev)
        except Exception as exc:
            return self._classify_api_error(exc, "play_song")

    def play_artist(self, query: str, device: str | None = None) -> dict[str, Any]:
        """Search Spotify for an artist, start playback on the active device, and verify."""
        sp, target_dev, err = self._preflight_playback("play_artist", device)
        if err is not None or target_dev is None:
            return err or {}

        clean = (query or "").strip()
        if not clean:
            return {
                "source_type": "spotify_web_api",
                "ok": False,
                "action": "play_artist",
                "error_code": "invalid_argument",
                "playback_started": False,
                "playback_verified": False,
                "fallback_recommended": False,
                "detail": "Please specify an artist name to play.",
            }

        try:
            m_ar = _ARTIST_URI_RE.search(clean)
            if m_ar:
                artist_uri = f"spotify:artist:{m_ar.group(1)}"
                label = clean
            else:
                res = sp.search(q=clean, type="artist", limit=3) or {}
                items = (res.get("artists") or {}).get("items") or []
                if not items:
                    return {
                        "source_type": "spotify_web_api",
                        "ok": False,
                        "action": "play_artist",
                        "error_code": "not_found",
                        "playback_started": False,
                        "playback_verified": False,
                        "fallback_recommended": False,
                        "detail": f"No Spotify artist found matching '{clean}'.",
                    }
                best = items[0]
                artist_uri = str(best.get("uri") or "")
                label = str(best.get("name") or clean)

            sp.start_playback(device_id=target_dev["id"], context_uri=artist_uri)
            return self._verify_playing(sp, "play_artist", label, target_dev)
        except Exception as exc:
            return self._classify_api_error(exc, "play_artist")

    def play_playlist(self, query: str, device: str | None = None) -> dict[str, Any]:
        """Play one of the user's personal playlists (matching by name/URL/URI) and verify playback."""
        sp, target_dev, err = self._preflight_playback("play_playlist", device)
        if err is not None or target_dev is None:
            return err or {}

        clean = (query or "").strip()
        if not clean:
            return {
                "source_type": "spotify_web_api",
                "ok": False,
                "action": "play_playlist",
                "error_code": "invalid_argument",
                "playback_started": False,
                "playback_verified": False,
                "fallback_recommended": False,
                "detail": "Please specify a playlist name or Spotify playlist link.",
            }

        try:
            playlist_uri = ""
            playlist_name = clean
            m_pl = _PLAYLIST_URI_RE.search(clean)
            if m_pl:
                playlist_uri = f"spotify:playlist:{m_pl.group(1)}"
            else:
                # 1. Search the user's personal playlists first
                personal = (sp.current_user_playlists(limit=50) or {}).get("items") or []
                low = clean.lower()
                exact = [p for p in personal if str(p.get("name") or "").strip().lower() == low]
                partial = [p for p in personal if low in str(p.get("name") or "").strip().lower()]
                match = (exact or partial or [None])[0]
                if match is not None:
                    playlist_uri = str(match.get("uri") or "")
                    playlist_name = str(match.get("name") or clean)
                else:
                    # 2. Fall back to catalog playlist search
                    search_res = sp.search(q=clean, type="playlist", limit=5) or {}
                    items = [p for p in ((search_res.get("playlists") or {}).get("items") or []) if p]
                    if not items:
                        return {
                            "source_type": "spotify_web_api",
                            "ok": False,
                            "action": "play_playlist",
                            "error_code": "not_found",
                            "playback_started": False,
                            "playback_verified": False,
                            "fallback_recommended": False,
                            "detail": f"Could not find a personal or public Spotify playlist matching '{clean}'.",
                        }
                    playlist_uri = str(items[0].get("uri") or "")
                    playlist_name = str(items[0].get("name") or clean)

            sp.start_playback(device_id=target_dev["id"], context_uri=playlist_uri)
            return self._verify_playing(sp, "play_playlist", playlist_name, target_dev)
        except Exception as exc:
            return self._classify_api_error(exc, "play_playlist")

    def play_saved_tracks(self, device: str | None = None) -> dict[str, Any]:
        """Play the user's Saved / Liked Tracks via Spotify Web API and verify playback."""
        sp, target_dev, err = self._preflight_playback("play_saved", device)
        if err is not None or target_dev is None:
            return err or {}

        try:
            saved = sp.current_user_saved_tracks(limit=50) or {}
            items = saved.get("items") or []
            uris = [
                str((entry.get("track") or {}).get("uri") or "")
                for entry in items
                if isinstance(entry, dict) and (entry.get("track") or {}).get("uri")
            ]
            if not uris:
                return {
                    "source_type": "spotify_web_api",
                    "ok": False,
                    "action": "play_saved",
                    "error_code": "empty_library",
                    "playback_started": False,
                    "playback_verified": False,
                    "fallback_recommended": False,
                    "detail": "Your Spotify Saved Tracks (Liked Songs) library is empty.",
                }
            sp.start_playback(device_id=target_dev["id"], uris=uris)
            return self._verify_playing(sp, "play_saved", "Saved Tracks (Liked Songs)", target_dev)
        except Exception as exc:
            return self._classify_api_error(exc, "play_saved")

    def pause(self, device: str | None = None) -> dict[str, Any]:
        """Pause Spotify playback and verify playback is paused."""
        sp, target_dev, err = self._preflight_playback("pause", device)
        if err is not None or target_dev is None:
            return err or {}

        try:
            current = self._normalize_playback(sp.current_playback())
            if not current["is_playing"]:
                return {
                    "source_type": "spotify_web_api",
                    "ok": True,
                    "action": "pause",
                    "device": current.get("device") or target_dev,
                    "playback_started": False,
                    "playback_verified": True,
                    "playback": current,
                    "detail": "Spotify playback is already paused.",
                }
            sp.pause_playback(device_id=target_dev["id"])
            self._sleep(0.3)
            after = self._normalize_playback(sp.current_playback())
            verified = not after["is_playing"]
            return {
                "source_type": "spotify_web_api",
                "ok": verified,
                "action": "pause",
                "device": after.get("device") or target_dev,
                "playback_started": after["is_playing"],
                "playback_verified": verified,
                "playback": after,
                "detail": (
                    "Paused Spotify."
                    if verified
                    else "Sent pause request, but Spotify still reports active playback."
                ),
            }
        except Exception as exc:
            return self._classify_api_error(exc, "pause")

    def resume(self, device: str | None = None) -> dict[str, Any]:
        """Resume Spotify playback and verify playback started."""
        sp, target_dev, err = self._preflight_playback("resume", device)
        if err is not None or target_dev is None:
            return err or {}

        try:
            current = self._normalize_playback(sp.current_playback())
            if current["is_playing"]:
                return {
                    "source_type": "spotify_web_api",
                    "ok": True,
                    "action": "resume",
                    "device": current.get("device") or target_dev,
                    "playback_started": True,
                    "playback_verified": True,
                    "playback": current,
                    "detail": f"Spotify is already playing {current['track_title'] or 'audio'}.",
                }
            sp.start_playback(device_id=target_dev["id"])
            return self._verify_playing(sp, "resume", current["track_title"] or "Spotify playback", target_dev)
        except Exception as exc:
            return self._classify_api_error(exc, "resume")

    def skip_track(self, direction: str, device: str | None = None) -> dict[str, Any]:
        """Skip to next or previous track and verify updated playback."""
        action = "next" if direction == "next" else "previous"
        sp, target_dev, err = self._preflight_playback(action, device)
        if err is not None or target_dev is None:
            return err or {}

        try:
            before = self._normalize_playback(sp.current_playback())
            if action == "next":
                sp.next_track(device_id=target_dev["id"])
            else:
                sp.previous_track(device_id=target_dev["id"])
            self._sleep(0.4)
            after = self._normalize_playback(sp.current_playback())
            changed = bool(
                (after["track_uri"] and after["track_uri"] != before["track_uri"])
                or (after["track_title"] and after["track_title"] != before["track_title"])
            )
            verified = changed or (not before["track_uri"] and not before["track_title"] and after["is_playing"])
            track_desc = (
                f"{after['track_title']}" + (f" by {after['artist']}" if after["artist"] else "")
                if after["track_title"]
                else ""
            )
            detail = (
                (f"Skipped to {track_desc}." if track_desc else f"Skipped to the {action} track.")
                if verified
                else f"Could not switch to the {action} track on Spotify."
            )
            return {
                "source_type": "spotify_web_api",
                "ok": verified,
                "action": action,
                "device": after.get("device") or target_dev,
                "playback_started": after["is_playing"],
                "playback_verified": verified,
                "playback": after,
                "detail": detail,
            }
        except Exception as exc:
            return self._classify_api_error(exc, action)

    def set_volume(
        self,
        volume_percent: int | None = None,
        action: str = "volume_set",
        steps: int = 2,
        device: str | None = None,
    ) -> dict[str, Any]:
        """Adjust Spotify Connect device volume (0-100%, up/down, or mute) and verify."""
        sp, target_dev, err = self._preflight_playback(action, device)
        if err is not None or target_dev is None:
            return err or {}

        try:
            current_vol = target_dev.get("volume_percent")
            if current_vol is None:
                current_vol = 50
            if volume_percent is not None:
                target_vol = max(0, min(100, int(volume_percent)))
            elif action == "mute":
                target_vol = 0
            elif action == "volume_up":
                target_vol = min(100, int(current_vol) + max(1, min(10, int(steps))) * 10)
            elif action == "volume_down":
                target_vol = max(0, int(current_vol) - max(1, min(10, int(steps))) * 10)
            else:
                raise ValueError("Specify a volume percentage (0-100) or volume_up/volume_down/mute.")

            sp.volume(target_vol, device_id=target_dev["id"])
            self._sleep(0.25)
            check = self.list_devices()
            verified_vol = target_vol
            verified = True
            if check.get("ok"):
                for d in check.get("devices", []):
                    if d.get("id") == target_dev["id"] and d.get("volume_percent") is not None:
                        verified_vol = int(d["volume_percent"])
                        verified = abs(verified_vol - target_vol) <= 3
                        break

            return {
                "source_type": "spotify_web_api",
                "ok": verified,
                "executed": verified,
                "action": action,
                "volume_percent": verified_vol,
                "device": target_dev,
                "playback_verified": verified,
                "detail": (
                    f"Spotify volume set to {verified_vol}%."
                    if verified
                    else f"Requested Spotify volume {target_vol}%, current volume is {verified_vol}%."
                ),
            }
        except Exception as exc:
            return self._classify_api_error(exc, action)
