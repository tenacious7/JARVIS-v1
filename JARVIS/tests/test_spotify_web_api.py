"""Comprehensive tests for official Spotify Web API OAuth (Spotipy), verified playback,
safety/fallback behavior, and existing HTTP server /callback integration.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from unittest import mock

JARVIS_ROOT = Path(__file__).resolve().parents[1]
if str(JARVIS_ROOT) not in sys.path:
    sys.path.insert(0, str(JARVIS_ROOT))

from agents.desktop.spotify_controller import (
    MediaSessionState,
    SpotifyController,
    SpotifyInstallInfo,
)
from agents.desktop.spotify_web_api import (
    DEFAULT_SPOTIFY_REDIRECT_URI,
    SPOTIFY_REQUIRED_SCOPES,
    SpotifyException,
    SpotifyWebAPIClient,
)
from core.intent_router import IntentRouter, IntentType
from core.orchestrator import JarvisOrchestrator
from server.web_server import run_server_in_background


class FakeSpotipyCacheHandler:
    """In-file cache handler mimicking spotipy.cache_handler.CacheFileHandler."""

    def __init__(self, cache_path: str) -> None:
        self.cache_path = Path(cache_path)

    def get_cached_token(self) -> dict[str, Any] | None:
        if not self.cache_path.exists():
            return None
        return json.loads(self.cache_path.read_text(encoding="utf-8"))

    def save_token_to_cache(self, token_info: dict[str, Any]) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps(token_info), encoding="utf-8")


class FakeSpotipyOAuth:
    """Deterministic Spotipy SpotifyOAuth stand-in for offline OAuth & CSRF verification."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        scope: str,
        cache_path: str,
        open_browser: bool = False,
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.scope = scope
        self.open_browser = open_browser
        self.cache_handler = FakeSpotipyCacheHandler(cache_path)
        self.exchanged_codes: list[str] = []

    def get_authorize_url(self, state: str | None = None) -> str:
        params = urllib.parse.urlencode(
            {
                "client_id": self.client_id,
                "response_type": "code",
                "redirect_uri": self.redirect_uri,
                "scope": self.scope,
                "state": state or "",
            }
        )
        return f"https://accounts.spotify.com/authorize?{params}"

    def get_access_token(self, code: str, as_dict: bool = True, check_cache: bool = False) -> dict[str, Any]:
        self.exchanged_codes.append(code)
        token = {
            "access_token": "FAKE_ACCESS_TOKEN_SECRET_999999",
            "refresh_token": "FAKE_REFRESH_TOKEN_SECRET_888888",
            "token_type": "Bearer",
            "expires_in": 3600,
            "scope": self.scope,
        }
        self.cache_handler.save_token_to_cache(token)
        return token

    def validate_token(self, token_info: dict[str, Any]) -> dict[str, Any]:
        return token_info


class FakeSpotipyClient:
    """Stateful Spotipy Web API mock verifying playback, devices, volume, playlists, and errors."""

    def __init__(
        self,
        *,
        product: str = "premium",
        display_name: str = "Alex Tester",
        devices: list[dict[str, Any]] | None = None,
        refuse_to_play: bool = False,
    ) -> None:
        self.product = product
        self.display_name = display_name
        self.refuse_to_play = refuse_to_play
        self._devices: list[dict[str, Any]] = (
            list(devices)
            if devices is not None
            else [
                {
                    "id": "dev-desktop-1",
                    "name": "Gaming PC",
                    "type": "Computer",
                    "is_active": True,
                    "is_restricted": False,
                    "volume_percent": 50,
                },
                {
                    "id": "dev-speaker-2",
                    "name": "Living Room Speaker",
                    "type": "Speaker",
                    "is_active": False,
                    "is_restricted": False,
                    "volume_percent": 35,
                },
            ]
        )
        self.is_playing = False
        self.current_track: dict[str, Any] = {
            "name": "Midnight City",
            "uri": "spotify:track:t1",
            "artists": [{"name": "M83"}],
            "album": {"name": "Hurry Up, We're Dreaming"},
        }
        self.playback_calls: list[dict[str, Any]] = []
        self.track_index = 0
        self._queue = [
            {
                "name": "Midnight City",
                "uri": "spotify:track:t1",
                "artists": [{"name": "M83"}],
                "album": {"name": "Hurry Up, We're Dreaming"},
            },
            {
                "name": "Starlight",
                "uri": "spotify:track:t2",
                "artists": [{"name": "Muse"}],
                "album": {"name": "Black Holes and Revelations"},
            },
        ]

    def _active_device(self) -> dict[str, Any] | None:
        for d in self._devices:
            if d.get("is_active"):
                return d
        return self._devices[0] if self._devices else None

    def current_user(self) -> dict[str, Any]:
        return {
            "id": "alex_tester",
            "display_name": self.display_name,
            "product": self.product,
            "country": "US",
        }

    def devices(self) -> dict[str, Any]:
        return {"devices": [dict(d) for d in self._devices]}

    def current_playback(self) -> dict[str, Any] | None:
        dev = self._active_device()
        if dev is None:
            return None
        return {
            "is_playing": self.is_playing,
            "device": dict(dev),
            "item": dict(self.current_track),
            "progress_ms": 12000,
        }

    def transfer_playback(self, device_id: str, force_play: bool = False) -> None:
        found = False
        for d in self._devices:
            is_target = d["id"] == device_id
            d["is_active"] = is_target
            if is_target:
                found = True
        if not found:
            raise SpotifyException(http_status=404, msg="Device not found", reason="NO_ACTIVE_DEVICE")
        if force_play and not self.refuse_to_play:
            self.is_playing = True

    def search(self, q: str, type: str = "track", limit: int = 5) -> dict[str, Any]:
        if type == "track":
            return {
                "tracks": {
                    "items": [
                        {
                            "name": f"{q.title()} (Studio)",
                            "uri": "spotify:track:searched123",
                            "artists": [{"name": "Searched Artist"}],
                            "album": {"name": "Searched Album"},
                        }
                    ]
                }
            }
        if type == "artist":
            return {
                "artists": {
                    "items": [{"name": q.title(), "uri": "spotify:artist:art123"}]
                }
            }
        if type == "playlist":
            return {
                "playlists": {
                    "items": [
                        {
                            "name": f"Catalog {q.title()}",
                            "uri": "spotify:playlist:cat999",
                            "owner": {"display_name": "Spotify"},
                        }
                    ]
                }
            }
        return {}

    def current_user_playlists(self, limit: int = 50) -> dict[str, Any]:
        return {
            "items": [
                {
                    "name": "Deep Focus Coding",
                    "uri": "spotify:playlist:personal001",
                    "owner": {"display_name": self.display_name},
                },
                {
                    "name": "Late Night Synthwave",
                    "uri": "spotify:playlist:personal002",
                    "owner": {"display_name": self.display_name},
                },
            ]
        }

    def current_user_saved_tracks(self, limit: int = 25) -> dict[str, Any]:
        return {
            "items": [
                {"track": self._queue[0]},
                {"track": self._queue[1]},
            ]
        }

    def start_playback(
        self,
        device_id: str | None = None,
        context_uri: str | None = None,
        uris: list[str] | None = None,
    ) -> None:
        if self.product == "free":
            raise SpotifyException(http_status=403, msg="Player command failed: Premium required", reason="PREMIUM_REQUIRED")
        if not self._devices:
            raise SpotifyException(http_status=404, msg="No active device found", reason="NO_ACTIVE_DEVICE")
        self.playback_calls.append(
            {"device_id": device_id, "context_uri": context_uri, "uris": uris}
        )
        if uris and uris[0] == "spotify:track:searched123":
            self.current_track = {
                "name": "Bohemian Rhapsody (Studio)",
                "uri": "spotify:track:searched123",
                "artists": [{"name": "Searched Artist"}],
                "album": {"name": "Searched Album"},
            }
        elif uris:
            self.current_track = dict(self._queue[0])
        if not self.refuse_to_play:
            self.is_playing = True

    def pause_playback(self, device_id: str | None = None) -> None:
        if self.product == "free":
            raise SpotifyException(http_status=403, msg="Premium required", reason="PREMIUM_REQUIRED")
        self.is_playing = False

    def next_track(self, device_id: str | None = None) -> None:
        self.track_index = (self.track_index + 1) % len(self._queue)
        self.current_track = dict(self._queue[self.track_index])
        self.is_playing = True

    def previous_track(self, device_id: str | None = None) -> None:
        self.track_index = (self.track_index - 1) % len(self._queue)
        self.current_track = dict(self._queue[self.track_index])
        self.is_playing = True

    def volume(self, volume_percent: int, device_id: str | None = None) -> None:
        dev = self._active_device()
        if dev is None:
            raise SpotifyException(http_status=404, msg="No active device found", reason="NO_ACTIVE_DEVICE")
        dev["volume_percent"] = volume_percent


def _build_temp_jarvis_root() -> Path:
    temp_dir = Path(tempfile.mkdtemp(prefix="jarvis_spotify_test_"))
    shutil.copytree(JARVIS_ROOT / "config", temp_dir / "config")
    shutil.copytree(JARVIS_ROOT / "web", temp_dir / "web")
    return temp_dir


class TestSpotifyWebAPIOAuthAndSecurity(unittest.TestCase):
    """Verify Spotipy OAuth flow, CSRF state checks, secure local cache, and zero secret leaks."""

    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="jarvis_sp_oauth_"))
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "SPOTIFY_CLIENT_ID": "test_client_id_abc123",
                "SPOTIFY_CLIENT_SECRET": "SUPER_SECRET_CLIENT_VALUE_XYZ987",
            },
            clear=False,
        )
        self.env_patch.start()
        self.fake_sp = FakeSpotipyClient()
        self.client = SpotifyWebAPIClient(
            data_dir=self.temp_dir,
            sleep_fn=lambda _s: None,
            auth_manager_factory=lambda **kw: FakeSpotipyOAuth(**kw),
            spotify_client_factory=lambda **_kw: self.fake_sp,
        )

    def tearDown(self) -> None:
        self.env_patch.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_missing_env_credentials_fail_safely(self) -> None:
        with mock.patch.dict(os.environ, {"SPOTIFY_CLIENT_ID": "", "SPOTIFY_CLIENT_SECRET": ""}, clear=False):
            c = SpotifyWebAPIClient(
                data_dir=self.temp_dir,
                auth_manager_factory=lambda **kw: FakeSpotipyOAuth(**kw),
            )
            ok, url, err = c.begin_auth()
            self.assertFalse(ok)
            self.assertEqual(url, "")
            self.assertIn("SPOTIFY_CLIENT_ID", err)
            status = c.get_status()
            self.assertFalse(status["credentials_configured"])
            self.assertFalse(status["connected"])

    def test_oauth_csrf_state_token_cache_and_disconnect(self) -> None:
        ok, auth_url, err = self.client.begin_auth()
        self.assertTrue(ok, err)
        parsed = urllib.parse.urlparse(auth_url)
        qs = urllib.parse.parse_qs(parsed.query)
        self.assertEqual(qs["redirect_uri"][0], DEFAULT_SPOTIFY_REDIRECT_URI)
        for scope in SPOTIFY_REQUIRED_SCOPES:
            self.assertIn(scope, qs["scope"][0])
        state = qs["state"][0]
        self.assertGreaterEqual(len(state), 20)

        # Reject invalid CSRF state
        ok_bad, _, err_bad = self.client.complete_auth(code="auth_code_1", state="tampered_state")
        self.assertFalse(ok_bad)
        self.assertIn("state", err_bad.lower())

        # Reject user denial
        ok_denied, _, err_denied = self.client.complete_auth(code="", state=state, error="access_denied")
        self.assertFalse(ok_denied)
        self.assertIn("access_denied", err_denied)

        # Valid code + state succeeds and caches token locally
        ok_good, status, err_good = self.client.complete_auth(code="valid_code_42", state=state)
        self.assertTrue(ok_good, err_good)
        self.assertTrue(status["connected"])
        self.assertEqual(status["account_name"], "Alex Tester")
        self.assertEqual(status["account_product"], "premium")
        self.assertTrue(self.client.cache_path.exists())

        if os.name != "nt":
            mode = stat.S_IMODE(self.client.cache_path.stat().st_mode)
            self.assertEqual(mode, 0o600)

        # Single-use state replay must be rejected
        ok_replay, _, err_replay = self.client.complete_auth(code="valid_code_42", state=state)
        self.assertFalse(ok_replay)
        self.assertIn("expired", err_replay.lower())

        # Zero secret/token leakage in sanitized status & errors
        serialized = json.dumps(self.client.get_status(include_devices=True))
        self.assertNotIn("SUPER_SECRET_CLIENT_VALUE_XYZ987", serialized)
        self.assertNotIn("FAKE_ACCESS_TOKEN_SECRET_999999", serialized)
        self.assertNotIn("FAKE_REFRESH_TOKEN_SECRET_888888", serialized)
        redacted = self.client._safe_error(
            RuntimeError("Bearer FAKE_ACCESS_TOKEN_SECRET_999999 client_secret=SUPER_SECRET_CLIENT_VALUE_XYZ987")
        )
        self.assertNotIn("FAKE_ACCESS_TOKEN_SECRET_999999", redacted)
        self.assertNotIn("SUPER_SECRET_CLIENT_VALUE_XYZ987", redacted)

        # Disconnect cleanly deletes token cache
        disconnected = self.client.disconnect()
        self.assertFalse(disconnected["connected"])
        self.assertFalse(self.client.cache_path.exists())


class TestSpotifyWebAPIPlaybackAndSafety(unittest.TestCase):
    """Verify real Spotify Web API playback verification, devices, volume, and honest Windows fallback."""

    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="jarvis_sp_play_"))
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "SPOTIFY_CLIENT_ID": "test_client_id_abc123",
                "SPOTIFY_CLIENT_SECRET": "test_client_secret_xyz987",
            },
            clear=False,
        )
        self.env_patch.start()

    def tearDown(self) -> None:
        self.env_patch.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _connected_client(self, fake_sp: FakeSpotipyClient) -> SpotifyWebAPIClient:
        client = SpotifyWebAPIClient(
            data_dir=self.temp_dir,
            sleep_fn=lambda _s: None,
            auth_manager_factory=lambda **kw: FakeSpotipyOAuth(**kw),
            spotify_client_factory=lambda **_kw: fake_sp,
        )
        ok, auth_url, _ = client.begin_auth()
        self.assertTrue(ok)
        state = urllib.parse.parse_qs(urllib.parse.urlparse(auth_url).query)["state"][0]
        ok2, _, err2 = client.complete_auth(code="ok_code", state=state)
        self.assertTrue(ok2, err2)
        return client

    def test_full_playback_devices_playlists_saved_tracks_and_volume(self) -> None:
        fake_sp = FakeSpotipyClient(product="premium")
        client = self._connected_client(fake_sp)

        # Search and play song
        song_res = client.play_song("Bohemian Rhapsody")
        self.assertTrue(song_res["ok"])
        self.assertTrue(song_res["playback_verified"])
        self.assertIn("Bohemian Rhapsody", song_res["detail"])

        # Play personal playlist (matches personal library before catalog)
        pl_res = client.play_playlist("Deep Focus")
        self.assertTrue(pl_res["ok"])
        self.assertTrue(pl_res["playback_verified"])
        self.assertEqual(fake_sp.playback_calls[-1]["context_uri"], "spotify:playlist:personal001")

        # Play saved tracks
        saved_res = client.play_saved_tracks()
        self.assertTrue(saved_res["ok"])
        self.assertTrue(saved_res["playback_verified"])
        self.assertEqual(len(fake_sp.playback_calls[-1]["uris"]), 2)

        # Next and previous track
        next_res = client.skip_track("next")
        self.assertTrue(next_res["ok"])
        self.assertIn("Starlight", next_res["detail"])

        prev_res = client.skip_track("previous")
        self.assertTrue(prev_res["ok"])
        self.assertIn("Midnight City", prev_res["detail"])

        # Pause and resume
        pause_res = client.pause()
        self.assertTrue(pause_res["ok"])
        self.assertFalse(fake_sp.is_playing)

        resume_res = client.resume()
        self.assertTrue(resume_res["ok"])
        self.assertTrue(fake_sp.is_playing)

        # Exact volume control verified
        vol_res = client.set_volume(72)
        self.assertTrue(vol_res["ok"])
        self.assertEqual(vol_res["volume_percent"], 72)

        # Playback status
        st_res = client.get_playback_status()
        self.assertTrue(st_res["ok"])
        self.assertTrue(st_res["playback"]["is_playing"])
        self.assertEqual(st_res["playback"]["track_title"], "Midnight City")

        # Available devices and transfer
        devs_res = client.list_devices()
        self.assertTrue(devs_res["ok"])
        self.assertEqual(devs_res["device_count"], 2)

        sel_res = client.select_device("Living Room Speaker")
        self.assertTrue(sel_res["ok"])
        self.assertEqual(sel_res["device"]["id"], "dev-speaker-2")
        self.assertTrue(sel_res["device"]["is_active"])

    def test_never_pretends_playback_succeeded_when_spotify_stays_paused(self) -> None:
        fake_sp = FakeSpotipyClient(product="premium", refuse_to_play=True)
        client = self._connected_client(fake_sp)

        res = client.play_song("Bohemian Rhapsody")
        self.assertFalse(res["ok"])
        self.assertFalse(res["playback_started"])
        self.assertFalse(res["playback_verified"])
        self.assertIn("did not confirm active playback", res["detail"].lower())

    def test_free_account_and_no_active_device_trigger_honest_local_fallback(self) -> None:
        playing_state = MediaSessionState(
            verified=True,
            session_found=True,
            is_spotify=True,
            playback_status="Playing",
            title="Local Track",
        )

        # 1. Free account -> honest eligibility failure + automatic local fallback
        free_sp = FakeSpotipyClient(product="free")
        free_client = self._connected_client(free_sp)
        controller = SpotifyController(platform_name="Windows", sleep_fn=lambda _s: None, web_api=free_client)

        with (
            mock.patch.object(controller, "detect_installation", return_value=SpotifyInstallInfo(installed=True, method="exe", executable_path="C:\\Spotify.exe")),
            mock.patch.object(controller, "is_spotify_running", return_value=True),
            mock.patch.object(controller, "open_spotify_uri", return_value=(True, "Opened URI")),
            mock.patch.object(controller, "send_media_session_command", return_value=(True, "GSMTC Play")),
            mock.patch.object(controller, "query_media_session", return_value=playing_state),
        ):
            out = controller.execute("play_song", query="Bohemian Rhapsody")
            self.assertTrue(out.get("fallback_used"))
            self.assertIn("premium", str(out.get("web_api_fallback_reason", "")).lower())
            self.assertIn("fallback", out.get("detail", "").lower())
            self.assertIn("premium", out.get("detail", "").lower())

        # 2. Premium account with no active devices -> honest fallback
        nodev_sp = FakeSpotipyClient(product="premium", devices=[])
        nodev_client = self._connected_client(nodev_sp)
        controller2 = SpotifyController(platform_name="Windows", sleep_fn=lambda _s: None, web_api=nodev_client)

        with (
            mock.patch.object(controller2, "detect_installation", return_value=SpotifyInstallInfo(installed=True, method="exe", executable_path="C:\\Spotify.exe")),
            mock.patch.object(controller2, "is_spotify_running", return_value=True),
            mock.patch.object(controller2, "send_media_session_command", return_value=(True, "GSMTC Play")),
            mock.patch.object(controller2, "query_media_session", return_value=playing_state),
        ):
            out2 = controller2.execute("play")
            self.assertTrue(out2.get("fallback_used"))
            self.assertIn("device", str(out2.get("web_api_fallback_reason", "")).lower())


class TestSpotifyHTTPServerAndOrchestratorIntegration(unittest.TestCase):
    """Verify existing JarvisHTTPServer /callback + /api/spotify/* endpoints, routing, and permissions."""

    def setUp(self) -> None:
        self.temp_dir = _build_temp_jarvis_root()
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "SPOTIFY_CLIENT_ID": "server_client_id_001",
                "SPOTIFY_CLIENT_SECRET": "SERVER_SUPER_SECRET_777",
            },
            clear=False,
        )
        self.env_patch.start()
        self.fake_sp = FakeSpotipyClient(product="premium")
        self.web_api = SpotifyWebAPIClient(
            data_dir=self.temp_dir / "data",
            sleep_fn=lambda _s: None,
            auth_manager_factory=lambda **kw: FakeSpotipyOAuth(**kw),
            spotify_client_factory=lambda **_kw: self.fake_sp,
        )
        self.orch = JarvisOrchestrator(
            project_root=self.temp_dir,
            spotify_web_api=self.web_api,
        )
        self.orch.initialize()
        self.server, self.port, _ = run_server_in_background(self.orch, host="127.0.0.1", port=0)
        self.base_url = f"http://127.0.0.1:{self.port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.orch.shutdown()
        self.env_patch.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _http(
        self,
        path: str,
        method: str = "GET",
        headers: dict[str, str] | None = None,
    ) -> tuple[int, str]:
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            method=method,
            headers=headers or {},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8")

    def test_existing_server_callback_and_spotify_api_routes(self) -> None:
        # 1. Start OAuth from existing server
        st, body = self._http("/api/spotify/auth-url")
        self.assertEqual(st, 200)
        data = json.loads(body)
        self.assertTrue(data["ok"])
        state = urllib.parse.parse_qs(urllib.parse.urlparse(data["url"]).query)["state"][0]

        # 2. Complete OAuth on /callback (same server, no extra port)
        cb_status, cb_html = self._http(f"/callback?code=server_code_9&state={urllib.parse.quote(state)}")
        self.assertEqual(cb_status, 200)
        self.assertIn("Spotify Connected", cb_html)
        self.assertIn("SPOTIFY_OAUTH_RESULT", cb_html)
        self.assertNotIn("SERVER_SUPER_SECRET_777", cb_html)
        self.assertNotIn("FAKE_ACCESS_TOKEN_SECRET_999999", cb_html)

        # 3. Verify /callback/ trailing slash also works safely and escapes XSS in error param
        xss_status, xss_html = self._http("/callback/?error=%3Cscript%3Ealert(1)%3C/script%3E")
        self.assertEqual(xss_status, 400)
        self.assertNotIn("<script>alert(1)</script>", xss_html)
        self.assertIn("&lt;script&gt;", xss_html)

        # 4. Inspect sanitized status & devices via /api/spotify/*
        st_status, st_body = self._http("/api/spotify/status")
        self.assertEqual(st_status, 200)
        st_json = json.loads(st_body)
        self.assertTrue(st_json["connected"])
        self.assertEqual(len(st_json["devices"]), 2)
        self.assertNotIn("SERVER_SUPER_SECRET_777", st_body)
        self.assertNotIn("FAKE_ACCESS_TOKEN_SECRET_999999", st_body)

        dev_status, dev_body = self._http("/api/spotify/devices")
        self.assertEqual(dev_status, 200)
        self.assertEqual(json.loads(dev_body)["device_count"], 2)

        # 5. Cross-origin POST /api/spotify/disconnect must be blocked (403)
        evil_status, _ = self._http(
            "/api/spotify/disconnect",
            method="POST",
            headers={"Origin": "https://evil.example.com"},
        )
        self.assertEqual(evil_status, 403)
        self.assertTrue(self.web_api.is_connected())

        # 6. Localhost POST /api/spotify/disconnect succeeds
        disc_status, disc_body = self._http(
            "/api/spotify/disconnect",
            method="POST",
            headers={"Origin": f"http://127.0.0.1:{self.port}"},
        )
        self.assertEqual(disc_status, 200)
        self.assertFalse(json.loads(disc_body)["status"]["connected"])

    def test_intent_routing_and_permission_enforcement(self) -> None:
        router = IntentRouter()

        r_status = router.route("What's playing on Spotify?")
        self.assertEqual(r_status.intent_type, IntentType.TOOL_REQUEST)
        self.assertEqual(r_status.tool_name, "spotify_status")

        r_devs = router.route("List my Spotify devices")
        self.assertEqual(r_devs.tool_name, "spotify_devices")

        r_sel = router.route("Switch Spotify to Living Room Speaker")
        self.assertEqual(r_sel.tool_name, "spotify_control")
        self.assertEqual(r_sel.tool_args, {"action": "select_device", "device": "Living Room Speaker"})

        r_vol = router.route("Set Spotify volume to 65%")
        self.assertEqual(r_vol.tool_name, "spotify_control")
        self.assertEqual(r_vol.tool_args, {"action": "volume_set", "volume_percent": 65})

        r_saved = router.route("Play my saved tracks")
        self.assertEqual(r_saved.tool_name, "spotify_control")
        self.assertEqual(r_saved.tool_args, {"action": "play_saved"})

        # Connect Spotify and verify read-only vs confirmation-enforced execution through orchestrator
        ok, auth_url, _ = self.web_api.begin_auth()
        self.assertTrue(ok)
        state = urllib.parse.parse_qs(urllib.parse.urlparse(auth_url).query)["state"][0]
        self.web_api.complete_auth(code="orch_code", state=state)

        # Read-only spotify_devices runs immediately with no confirmation
        turn_devs = self.orch.handle_input("List my Spotify devices")
        self.assertIsNone(turn_devs.pending_confirmation)
        self.assertIn("Gaming PC", turn_devs.response_text)
        self.assertIn("Living Room Speaker", turn_devs.response_text)

        # Mutating spotify_control enforces confirmation first, then executes once on "yes"
        turn_vol = self.orch.handle_input("Set Spotify volume to 65%")
        self.assertIsNotNone(turn_vol.pending_confirmation)
        turn_yes = self.orch.handle_input("yes")
        self.assertIsNone(turn_yes.pending_confirmation)
        self.assertIn("65%", turn_yes.response_text)


if __name__ == "__main__":
    unittest.main()
