"""Phase 4 regression tests: confirmation state machine, 3-level persistent permissions,
narrow scoping, honest mocked Spotify playback verification, multi-turn flows, and GUI HTTP API.

NOTE ON MOCKED VS. LIVE TESTS:
- SQLite permission persistence, restart reload, confirmation state machine, file confinement,
  and local HTTP API routes run live against real SQLite and real localhost HTTP sockets.
- Windows Spotify detection, launching, URI deep-linking, and GSMTC playback verification use
  a deterministic MockSpotifyController (no live Windows desktop/Spotify runtime in Linux CI).
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from agents.desktop.spotify_controller import (
    MediaSessionState,
    SpotifyController,
    SpotifyInstallInfo,
)
from ai.llm_client import BaseLLMProvider, ChatResponse, LocalModelInfo, StreamChunk
from core.orchestrator import JarvisOrchestrator
from server.web_server import run_server_in_background


class CountingLLMProvider(BaseLLMProvider):
    """Records every LLM invocation so tests can prove confirmations bypass the LLM."""

    provider_name = "ollama"

    def __init__(self, reply: str = "General chat response.") -> None:
        self.reply = reply
        self.calls: list[list[dict[str, Any]]] = []

    def is_service_running(self) -> bool:
        return True

    def get_service_version(self) -> str | None:
        return "0.5.7"

    def list_models(self) -> list[LocalModelInfo]:
        return [LocalModelInfo(name="qwen2.5:3b", size_bytes=1_950_000_000, family="qwen2")]

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        options: dict[str, Any] | None = None,
    ) -> ChatResponse:
        self.calls.append(list(messages))
        return ChatResponse(content=self.reply, model=model, provider=self.provider_name)

    def chat_stream(self, model: str, messages: list[dict[str, Any]], options=None, cancel_event=None):
        self.calls.append(list(messages))
        yield StreamChunk(delta=self.reply, done=True, model=model)


class MockSpotifyController(SpotifyController):
    """Deterministic mocked Windows Spotify controller for repeatable cross-platform tests."""

    def __init__(
        self,
        installed: bool = True,
        running: bool = False,
        play_verifies_as_playing: bool = True,
        launch_succeeds: bool = True,
        track_title: str = "Time",
        track_artist: str = "Hans Zimmer",
    ) -> None:
        super().__init__(platform_name="Windows", sleep_fn=lambda _s: None)
        self.installed = installed
        self.running = running
        self.play_verifies_as_playing = play_verifies_as_playing
        self.launch_succeeds = launch_succeeds
        self.track_title = track_title
        self.track_artist = track_artist
        self.playback_status = "Paused" if running else "Closed"

        self.launch_count = 0
        self.uri_history: list[str] = []
        self.command_history: list[str] = []

    def detect_installation(self) -> SpotifyInstallInfo:
        if not self.installed:
            return SpotifyInstallInfo(
                installed=False,
                method="none",
                executable_path=None,
                detail="Mock: Spotify is not installed.",
            )
        return SpotifyInstallInfo(
            installed=True,
            method="exe",
            executable_path=r"C:\Users\Test\AppData\Roaming\Spotify\Spotify.exe",
            detail="Mock: Found Spotify desktop executable.",
        )

    def is_spotify_running(self) -> bool:
        return self.running

    def launch_spotify(self, install: SpotifyInstallInfo) -> tuple[bool, str]:
        self.launch_count += 1
        if not self.launch_succeeds:
            return False, "Mock: Failed to spawn Spotify.exe."
        self.running = True
        if self.playback_status == "Closed":
            self.playback_status = "Paused"
        return True, f"Mock: Launched Spotify from {install.executable_path}."

    def open_spotify_uri(self, uri: str) -> tuple[bool, str]:
        self.uri_history.append(uri)
        return True, f"Mock: Opened URI '{uri}'."

    def query_media_session(self) -> MediaSessionState:
        if not self.running:
            return MediaSessionState(
                verified=True,
                session_found=False,
                is_spotify=False,
                playback_status="Closed",
            )
        return MediaSessionState(
            verified=True,
            session_found=True,
            is_spotify=True,
            source_app_id="Spotify.exe",
            playback_status=self.playback_status,
            title=self.track_title,
            artist=self.track_artist,
            album="Inception",
        )

    def send_media_session_command(self, action: str) -> tuple[bool, str]:
        self.command_history.append(action)
        if action in ("play", "resume"):
            if self.play_verifies_as_playing:
                self.playback_status = "Playing"
            else:
                self.playback_status = "Paused"
            return True, f"Mock GSMTC '{action}' sent."
        if action in ("pause", "stop"):
            self.playback_status = "Paused"
            return True, f"Mock GSMTC '{action}' sent."
        if action in ("next", "previous"):
            self.track_title = "Cornfield Chase" if action == "next" else "Mombasa"
            self.playback_status = "Playing"
            return True, f"Mock GSMTC '{action}' sent."
        return False, f"Mock unsupported command '{action}'."

    def click_spotify_play_button(
        self,
        query: str = "",
        uri_used: str | None = None,
        click_mode: str = "invoke",
    ) -> tuple[bool, str]:
        return False, "Mock UIA skipped."


class TestPhase4PermissionsAndSpotify(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = Path(tempfile.mkdtemp(prefix="jarvis_phase4_test_"))
        shutil.copytree(PROJECT_ROOT / "config", self._temp_dir / "config")
        shutil.copytree(PROJECT_ROOT / "web", self._temp_dir / "web")

    def tearDown(self) -> None:
        shutil.rmtree(self._temp_dir, ignore_errors=True)

    def _make_orchestrator(
        self,
        llm: CountingLLMProvider | None = None,
        spotify: MockSpotifyController | None = None,
        ttl: float = 300.0,
    ) -> tuple[JarvisOrchestrator, CountingLLMProvider, MockSpotifyController]:
        provider = llm or CountingLLMProvider()
        sp = spotify or MockSpotifyController()
        orch = JarvisOrchestrator(
            project_root=self._temp_dir,
            llm_provider=provider,
            spotify_controller=sp,
            confirmation_ttl_seconds=ttl,
        )
        orch.initialize()
        return orch, provider, sp

    # ------------------------------------------------------------------
    # 1, 2, 5, 6: First-time permission, confirmation once-only (no loop),
    #             remembered low-risk permission, narrow scoping, duplicate rejection
    # ------------------------------------------------------------------

    def test_01_02_05_06_confirmation_once_no_loop_remembered_narrow_scope_and_duplicate_reject(
        self,
    ) -> None:
        orch, llm, spotify = self._make_orchestrator()
        try:
            sess = orch.ensure_session()

            # Test 1: First-time permission request for opening Spotify asks once
            turn1 = orch.handle_input("Open Spotify", session_id=sess.id)
            self.assertIsNotNone(turn1.pending_confirmation)
            assert turn1.pending_confirmation is not None
            action_id = turn1.pending_confirmation.id
            self.assertEqual(turn1.pending_confirmation.tool_name, "open_application")
            self.assertEqual(turn1.pending_confirmation.risk_level, "low")
            self.assertEqual(turn1.pending_confirmation.scope_key, "app:spotify")
            self.assertEqual(spotify.launch_count, 0)
            self.assertEqual(len(llm.calls), 0)

            # Test 5: Natural confirmation ("yes") resolves pending action directly WITHOUT LLM
            # and NEVER re-asks for confirmation in a loop.
            turn2 = orch.handle_input("yes", session_id=sess.id)
            self.assertIsNone(turn2.pending_confirmation)
            self.assertEqual(turn2.used_tool, "open_application")
            self.assertEqual(spotify.launch_count, 1)
            self.assertEqual(len(llm.calls), 0)
            self.assertIn("spotify", turn2.response_text.lower())

            # Test 6a: Calling resolve_confirmation again with the SAME action ID is rejected
            # and does NOT execute a second time.
            dup_res = orch.resolve_confirmation(action_id, approved=True)
            self.assertIn("already been approved or executed", dup_res.response_text.lower())
            self.assertEqual(spotify.launch_count, 1)

            # Test 6b: Typing "yes" again in chat does NOT re-execute the completed action
            spotify.running = False
            turn_extra_yes = orch.handle_input("yes", session_id=sess.id)
            self.assertIsNone(turn_extra_yes.used_tool)
            self.assertEqual(spotify.launch_count, 1)

            # Test 2a: Remembered low-risk permission executes directly on second request
            turn3 = orch.handle_input("Open Spotify", session_id=sess.id)
            self.assertIsNone(turn3.pending_confirmation)
            self.assertEqual(turn3.used_tool, "open_application")
            self.assertEqual(spotify.launch_count, 2)

            # Test 2b: Narrow scope — approving app:spotify MUST NOT authorize app:calculator
            # or destructive tools like delete_file.
            calc_turn = orch.handle_input("Open calculator", session_id=sess.id)
            self.assertIsNotNone(calc_turn.pending_confirmation)
            assert calc_turn.pending_confirmation is not None
            self.assertEqual(calc_turn.pending_confirmation.scope_key, "app:calculator")

            del_check = orch.permissions.check_permission("delete_file", arguments={"path": "a.txt"})
            self.assertTrue(del_check.requires_confirmation)
        finally:
            orch.shutdown()

    # ------------------------------------------------------------------
    # 3 & 4: Persistence across restart & revocation
    # ------------------------------------------------------------------

    def test_03_04_permission_persists_across_restart_and_revocation_reprompts(self) -> None:
        # Instance 1: approve spotify playback once
        orch1, _llm1, sp1 = self._make_orchestrator()
        try:
            sess = orch1.ensure_session()
            t1 = orch1.handle_input("Play music on Spotify", session_id=sess.id)
            self.assertIsNotNone(t1.pending_confirmation)
            t2 = orch1.handle_input("go ahead", session_id=sess.id)
            self.assertIsNone(t2.pending_confirmation)
            self.assertEqual(t2.used_tool, "spotify_control")
            self.assertEqual(sp1.launch_count, 1)

            snap = orch1.list_granted_permissions_snapshot()
            self.assertEqual(len(snap["permissions"]), 1)
            perm_id = snap["permissions"][0]["id"]
            self.assertEqual(snap["permissions"][0]["scope_key"], "spotify:playback")
        finally:
            orch1.shutdown()

        # Instance 2 (simulates full app restart / OS reboot on same SQLite database)
        orch2, _llm2, sp2 = self._make_orchestrator()
        try:
            sess2 = orch2.ensure_session()
            # Remembered permission still active -> executes immediately without asking
            t3 = orch2.handle_input("Play music on Spotify", session_id=sess2.id)
            self.assertIsNone(t3.pending_confirmation)
            self.assertEqual(t3.used_tool, "spotify_control")
            self.assertEqual(sp2.launch_count, 1)

            # Test 4: Revoke permission -> next call MUST require confirmation again
            revoked = orch2.permission_store.revoke_permission(perm_id)
            self.assertTrue(revoked)

            t4 = orch2.handle_input("Play music on Spotify", session_id=sess2.id)
            self.assertIsNotNone(t4.pending_confirmation)
            self.assertEqual(sp2.launch_count, 1)
        finally:
            orch2.shutdown()

    # ------------------------------------------------------------------
    # 7: Cancellation prevents execution and cannot be re-approved
    # ------------------------------------------------------------------

    def test_07_cancellation_prevents_execution_and_blocks_later_approval(self) -> None:
        orch, llm, spotify = self._make_orchestrator()
        try:
            sess = orch.ensure_session()
            t1 = orch.handle_input("Open Spotify", session_id=sess.id)
            self.assertIsNotNone(t1.pending_confirmation)
            assert t1.pending_confirmation is not None
            action_id = t1.pending_confirmation.id

            t2 = orch.handle_input("don't do it", session_id=sess.id)
            self.assertIn("cancelled", t2.response_text.lower())
            self.assertEqual(spotify.launch_count, 0)
            self.assertEqual(len(llm.calls), 0)

            # Attempting to approve the cancelled action ID must be rejected
            late_approve = orch.resolve_confirmation(action_id, approved=True)
            self.assertIn("cancelled", late_approve.response_text.lower())
            self.assertEqual(spotify.launch_count, 0)
        finally:
            orch.shutdown()

    # ------------------------------------------------------------------
    # 8: Expired pending action rejected cleanly
    # ------------------------------------------------------------------

    def test_08_expired_pending_action_is_rejected_without_execution(self) -> None:
        orch, _llm, spotify = self._make_orchestrator()
        try:
            sess = orch.ensure_session()
            t1 = orch.handle_input("Open Spotify", session_id=sess.id)
            self.assertIsNotNone(t1.pending_confirmation)
            assert t1.pending_confirmation is not None
            action_id = t1.pending_confirmation.id

            # Force expiration deterministically
            orch.confirmations.expire_action_for_testing(action_id)

            res = orch.resolve_confirmation(action_id, approved=True)
            self.assertIn("expired", res.response_text.lower())
            self.assertEqual(spotify.launch_count, 0)
        finally:
            orch.shutdown()

    # ------------------------------------------------------------------
    # 9: High-risk actions ALWAYS require confirmation & NEVER persist
    # ------------------------------------------------------------------

    def test_09_high_risk_actions_always_confirm_and_never_remember(self) -> None:
        orch, _llm, _spotify = self._make_orchestrator()
        try:
            sess = orch.ensure_session()

            # Direct store guard rejects high-risk persistent grant
            with self.assertRaises(ValueError):
                orch.permission_store.grant_permission(
                    tool_name="delete_file",
                    scope_key="file:delete:test.txt",
                    scope_label="Delete test.txt",
                    risk_level="high",
                )

            # Create two workspace files to test repeated delete_file confirmations
            r1 = orch.mcp.execute_tool(
                "create_text_file",
                {"path": "temp1.txt", "content": "one"},
                user_confirmed=True,
            )
            r2 = orch.mcp.execute_tool(
                "create_text_file",
                {"path": "temp2.txt", "content": "two"},
                user_confirmed=True,
            )
            self.assertTrue(r1.success and r2.success)

            # Create high-risk pending confirmation for delete_file
            pending_del = orch.create_pending_confirmation(
                session_id=sess.id,
                tool_name="delete_file",
                arguments={"path": "temp1.txt"},
            )
            self.assertEqual(pending_del.risk_level, "high")
            self.assertFalse(pending_del.can_remember)

            # Even if caller passes remember=True, high-risk approval MUST NOT be persisted
            res_del = orch.resolve_confirmation(pending_del.id, approved=True, remember=True)
            self.assertEqual(res_del.used_tool, "delete_file")
            self.assertEqual(len(orch.permission_store.list_permissions()), 0)

            # Second delete_file still requires explicit confirmation
            check2 = orch.permissions.check_permission("delete_file", arguments={"path": "temp2.txt"})
            self.assertTrue(check2.requires_confirmation)
            self.assertEqual(check2.risk_level.value, "high")

            # Force-terminating a process is elevated to HIGH risk and cannot be remembered
            force_check = orch.permissions.check_permission(
                "stop_process", arguments={"pid": 99999, "force": True}
            )
            self.assertEqual(force_check.risk_level.value, "high")
            self.assertFalse(force_check.can_remember)
        finally:
            orch.shutdown()

    # ------------------------------------------------------------------
    # 10 & 11: Spotify opening + honest playback verification (Playing vs Paused)
    # ------------------------------------------------------------------

    def test_10_11_spotify_opening_and_honest_playback_verification(self) -> None:
        # Case A: Mocked Windows GSMTC verifies Playing
        sp_playing = MockSpotifyController(
            installed=True,
            running=False,
            play_verifies_as_playing=True,
            track_title="Interstellar Main Theme",
            track_artist="Hans Zimmer",
        )
        orch_a, _llm_a, _ = self._make_orchestrator(spotify=sp_playing)
        try:
            res = orch_a.mcp.execute_tool(
                "spotify_control",
                {"action": "play"},
                user_confirmed=True,
            )
            self.assertTrue(res.success)
            self.assertTrue(res.output["opened"])
            self.assertTrue(res.output["playback_verified"])
            self.assertEqual(sp_playing.launch_count, 1)
            self.assertIn("play", sp_playing.command_history)
            self.assertIn("verified playing", res.output["detail"].lower())
        finally:
            orch_a.shutdown()

        # Case B: Spotify opens, play command sent, but GSMTC reports Paused (NOT playing)
        # Jarvis MUST NOT falsely claim music is playing.
        sp_paused = MockSpotifyController(
            installed=True,
            running=False,
            play_verifies_as_playing=False,
        )
        orch_b, _llm_b, _ = self._make_orchestrator(spotify=sp_paused)
        try:
            sess = orch_b.ensure_session()
            t1 = orch_b.handle_input("Play music on Spotify", session_id=sess.id)
            self.assertIsNotNone(t1.pending_confirmation)
            t2 = orch_b.handle_input("proceed", session_id=sess.id)
            self.assertIn("could not verify", t2.response_text.lower())
            self.assertNotIn("verified playing", t2.response_text.lower())
        finally:
            orch_b.shutdown()

    # ------------------------------------------------------------------
    # 12: Failed tool execution is reported honestly
    # ------------------------------------------------------------------

    def test_12_failed_tool_execution_is_reported_honestly(self) -> None:
        sp_missing = MockSpotifyController(installed=False)
        orch, _llm, _ = self._make_orchestrator(spotify=sp_missing)
        try:
            sess = orch.ensure_session()
            t1 = orch.handle_input("Play music on Spotify", session_id=sess.id)
            self.assertIsNotNone(t1.pending_confirmation)
            t2 = orch.handle_input("yes", session_id=sess.id)
            self.assertIn("does not appear to be installed", t2.response_text.lower())
            self.assertNotIn("verified playing", t2.response_text.lower())

            # Also verify an actual tool error is surfaced honestly
            p_err = orch.create_pending_confirmation(
                session_id=sess.id,
                tool_name="delete_file",
                arguments={"path": "nonexistent_file_xyz.txt"},
            )
            err_turn = orch.resolve_confirmation(p_err.id, approved=True)
            self.assertIn("failed or was blocked", err_turn.response_text.lower())
        finally:
            orch.shutdown()

    # ------------------------------------------------------------------
    # 13: Multiple pending actions isolated & unrelated message ignored
    # ------------------------------------------------------------------

    def test_13_multiple_pending_actions_isolated_and_unrelated_message_not_confirmation(self) -> None:
        orch, llm, spotify = self._make_orchestrator()
        try:
            s1 = orch.memory.create_session(title="Session 1")
            s2 = orch.memory.create_session(title="Session 2")

            t_s1 = orch.handle_input("Open Spotify", session_id=s1.id)
            t_s2 = orch.handle_input("Open calculator", session_id=s2.id)
            assert t_s1.pending_confirmation is not None
            assert t_s2.pending_confirmation is not None
            self.assertNotEqual(t_s1.pending_confirmation.id, t_s2.pending_confirmation.id)

            # Unrelated message in Session 1 must NOT trigger or confuse Session 1's pending Spotify open
            unrelated = orch.handle_input("What is the capital of Japan?", session_id=s1.id)
            self.assertEqual(spotify.launch_count, 0)
            self.assertEqual(len(llm.calls), 1)
            self.assertEqual(unrelated.response_text, "General chat response.")

            # Approving Session 1's pending action executes ONLY Session 1 (Spotify),
            # leaving Session 2's calculator confirmation still pending.
            approved_s1 = orch.handle_input("confirm", session_id=s1.id)
            self.assertEqual(approved_s1.used_tool, "open_application")
            self.assertEqual(spotify.launch_count, 1)

            still_pending_s2 = orch.confirmations.get_active_for_session(s2.id)
            self.assertIsNotNone(still_pending_s2)
            assert still_pending_s2 is not None
            self.assertEqual(still_pending_s2.id, t_s2.pending_confirmation.id)
        finally:
            orch.shutdown()

    # ------------------------------------------------------------------
    # 14: Multi-turn conversational flows ("Play music." -> "Spotify" -> "Yes",
    #     favourite playlist ask-once & remember, follow-up commands)
    # ------------------------------------------------------------------

    def test_14_multiturn_music_clarification_favourite_playlist_and_followups(self) -> None:
        sp = MockSpotifyController(installed=True, running=False, play_verifies_as_playing=True)
        orch, llm, _ = self._make_orchestrator(spotify=sp)
        try:
            sess = orch.ensure_session()

            # Step 1: Ambiguous "Play music." asks which music source
            turn1 = orch.handle_input("Play music.", session_id=sess.id)
            self.assertIsNone(turn1.pending_confirmation)
            self.assertIn("which music source", turn1.response_text.lower())

            # Step 2: User answers "Spotify" -> asks permission once
            turn2 = orch.handle_input("Spotify", session_id=sess.id)
            self.assertIsNotNone(turn2.pending_confirmation)
            assert turn2.pending_confirmation is not None
            self.assertEqual(turn2.pending_confirmation.tool_name, "spotify_control")

            # Step 3: User says "do it" -> executes once & remembers spotify:playback
            turn3 = orch.handle_input("do it", session_id=sess.id)
            self.assertIsNone(turn3.pending_confirmation)
            self.assertEqual(turn3.used_tool, "spotify_control")
            self.assertEqual(sp.launch_count, 1)
            self.assertIn("verified playing", turn3.response_text.lower())

            # Step 4: "Play my favourite playlist" -> asks once (never invents a playlist name)
            turn4 = orch.handle_input("Play my favourite playlist", session_id=sess.id)
            self.assertIn("don't know which playlist", turn4.response_text.lower())

            # Step 5: User provides playlist name -> saves in user_facts and opens URI
            turn5 = orch.handle_input("Deep Focus Coding", session_id=sess.id)
            self.assertEqual(turn5.used_tool, "spotify_control")
            saved_fact = orch.memory.get_fact("favourite_playlist")
            self.assertIsNotNone(saved_fact)
            assert saved_fact is not None
            self.assertEqual(saved_fact.fact_value, "Deep Focus Coding")
            self.assertTrue(any("Deep%20Focus%20Coding" in u for u in sp.uri_history))

            # Step 6: Follow-up "Stop playing" pauses Spotify directly using remembered permission
            turn6 = orch.handle_input("Stop playing", session_id=sess.id)
            self.assertIsNone(turn6.pending_confirmation)
            self.assertEqual(turn6.used_tool, "spotify_control")
            self.assertIn("paused", turn6.response_text.lower())

            # Step 7: Follow-up "Play the previous playlist" reuses remembered playlist context
            turn7 = orch.handle_input("Play the previous playlist", session_id=sess.id)
            self.assertIsNone(turn7.pending_confirmation)
            self.assertEqual(turn7.used_tool, "spotify_control")
            self.assertGreaterEqual(len(sp.uri_history), 2)

            # None of those deterministic desktop/music turns needed an LLM call!
            self.assertEqual(len(llm.calls), 0)
        finally:
            orch.shutdown()

    # ------------------------------------------------------------------
    # 15: Local HTTP Permissions Manager & SSE confirmation flow
    # ------------------------------------------------------------------

    def test_15_http_permissions_api_and_sse_confirmation_resolution(self) -> None:
        orch, _llm, sp = self._make_orchestrator()
        server, port, _thread = run_server_in_background(orch, host="127.0.0.1", port=0)
        base_url = f"http://127.0.0.1:{port}"
        try:
            sess = orch.ensure_session()

            # Trigger pending confirmation via SSE stream
            req1 = urllib.request.Request(
                f"{base_url}/api/chat/stream",
                data=json.dumps({"message": "Open Spotify", "session_id": sess.id}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req1, timeout=5) as resp:
                sse1 = resp.read().decode("utf-8")
            self.assertIn('"type": "confirmation"', sse1)
            self.assertIn('"scope_key": "app:spotify"', sse1)

            # Confirm via natural chat "yes" over SSE stream -> executes once, no second confirmation
            req2 = urllib.request.Request(
                f"{base_url}/api/chat/stream",
                data=json.dumps({"message": "yes", "session_id": sess.id}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req2, timeout=5) as resp:
                sse2 = resp.read().decode("utf-8")
            self.assertNotIn('"type": "confirmation"', sse2)
            self.assertEqual(sp.launch_count, 1)

            # GET /api/permissions lists the newly remembered scope + high-risk policies
            with urllib.request.urlopen(f"{base_url}/api/permissions", timeout=5) as resp:
                perms_data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(len(perms_data["permissions"]), 1)
            perm_id = perms_data["permissions"][0]["id"]
            self.assertEqual(perms_data["permissions"][0]["scope_key"], "app:spotify")
            self.assertGreater(len(perms_data["high_risk_policies"]), 0)

            # DELETE /api/permissions/<id> revokes it cleanly
            del_req = urllib.request.Request(
                f"{base_url}/api/permissions/{perm_id}",
                method="DELETE",
            )
            with urllib.request.urlopen(del_req, timeout=5) as resp:
                del_body = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(del_body["revoked"])

            with urllib.request.urlopen(f"{base_url}/api/permissions", timeout=5) as resp:
                after_del = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(len(after_del["permissions"]), 0)
        finally:
            server.shutdown()
            server.server_close()
            orch.shutdown()


if __name__ == "__main__":
    unittest.main()
