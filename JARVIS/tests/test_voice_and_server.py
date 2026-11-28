"""Tests for voice subsystem configuration, missing-dependency fallback, markdown TTS cleaning, and local web server API."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ai.llm_client import BaseLLMProvider, ChatResponse, LocalModelInfo, StreamChunk
from core.orchestrator import JarvisOrchestrator
from server.web_server import run_server_in_background
from voice.text_to_speech import strip_markdown_for_speech


class StreamingMockProvider(BaseLLMProvider):
    provider_name = "ollama"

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
        return ChatResponse(content="Streamed hello from Jarvis.", model=model, provider="ollama")

    def chat_stream(self, model: str, messages: list[dict[str, Any]], options=None, cancel_event=None):
        yield StreamChunk(delta="Streamed ", done=False, model=model)
        yield StreamChunk(delta="hello from Jarvis.", done=True, model=model)


class TestVoiceAndWebServer(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = Path(tempfile.mkdtemp(prefix="jarvis_web_test_"))
        shutil.copytree(PROJECT_ROOT / "config", self._temp_dir / "config")
        shutil.copytree(PROJECT_ROOT / "web", self._temp_dir / "web")

    def tearDown(self) -> None:
        shutil.rmtree(self._temp_dir, ignore_errors=True)

    def test_markdown_and_code_block_stripping_for_tts(self) -> None:
        sample = (
            "## Summary\n"
            "Here is **important** `python` code:\n"
            "```python\nprint('secret_code_not_read')\n```\n"
            "Visit [Docs](https://example.com) for details."
        )
        spoken = strip_markdown_for_speech(sample)
        self.assertNotIn("```", spoken)
        self.assertNotIn("secret_code_not_read", spoken)
        self.assertNotIn("**", spoken)
        self.assertIn("Summary", spoken)
        self.assertIn("important", spoken)
        self.assertIn("Docs", spoken)

    def test_missing_voice_dependencies_fail_gracefully_without_crashing_text_mode(self) -> None:
        orch = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=StreamingMockProvider())
        try:
            orch.initialize()
            # Enable voice in settings even without Whisper/Piper installed
            orch.update_user_settings(
                {"voice": {"enabled": True, "stt_enabled": True, "tts_enabled": True, "speech_speed": 1.25}}
            )
            self.assertEqual(orch.voice.tts.speech_speed, 1.25)

            ok_tts, wav_path, msg_tts = orch.voice.synthesize_response("Hello world")
            self.assertFalse(ok_tts)
            self.assertIsNone(wav_path)
            self.assertIn("not ready", msg_tts.lower())

            ok_stt, msg_stt = orch.voice.transcribe_wav_bytes(b"not-a-wav")
            self.assertFalse(ok_stt)
            self.assertIn("invalid wav", msg_stt.lower())

            # Text chat still operates normally
            turn = orch.handle_input("Hello")
            self.assertIn("Streamed hello", turn.response_text)
        finally:
            orch.shutdown()

    def test_local_http_server_gui_api_and_sse_streaming(self) -> None:
        orch = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=StreamingMockProvider())
        orch.initialize()
        server, port, _thread = run_server_in_background(orch, host="127.0.0.1", port=0)
        base_url = f"http://127.0.0.1:{port}"

        try:
            # 1. Health & static GUI index.html
            with urllib.request.urlopen(f"{base_url}/api/health", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(json.loads(resp.read().decode())["status"], "ok")

            with urllib.request.urlopen(f"{base_url}/", timeout=3) as resp:
                html = resp.read().decode("utf-8")
                self.assertIn("JARVIS", html)

            # 2. Live status endpoint returns real system telemetry
            with urllib.request.urlopen(f"{base_url}/api/status", timeout=5) as resp:
                status_data = json.loads(resp.read().decode())
                self.assertTrue(status_data["ollama"]["connected"])
                self.assertEqual(status_data["model"]["active"], "qwen2.5:3b")
                self.assertIn("memory", status_data["system"])

            # 3. Create, rename, and stream a chat message into a conversation
            create_req = urllib.request.Request(
                f"{base_url}/api/conversations",
                data=json.dumps({"title": "API Test Chat"}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(create_req, timeout=3) as resp:
                created = json.loads(resp.read().decode())["conversation"]
                sid = created["id"]

            stream_req = urllib.request.Request(
                f"{base_url}/api/chat/stream",
                data=json.dumps({"message": "Hello GUI", "session_id": sid}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(stream_req, timeout=5) as resp:
                sse_body = resp.read().decode("utf-8")
                self.assertIn('"type": "token"', sse_body)
                self.assertIn("Streamed ", sse_body)
                self.assertIn('"type": "done"', sse_body)

            # 4. Settings PUT persists temperature & memory window
            put_req = urllib.request.Request(
                f"{base_url}/api/settings",
                data=json.dumps({"model": {"temperature": 0.45}, "memory": {"max_context_messages": 20}}).encode(),
                headers={"Content-Type": "application/json"},
                method="PUT",
            )
            with urllib.request.urlopen(put_req, timeout=3) as resp:
                saved = json.loads(resp.read().decode())["settings"]
                self.assertEqual(saved["model"]["temperature"], 0.45)
                self.assertEqual(saved["memory"]["max_context_messages"], 20)

            # 5. Cross-origin POST request is rejected (403 Forbidden)
            bad_origin_req = urllib.request.Request(
                f"{base_url}/api/conversations",
                data=json.dumps({"title": "Evil"}).encode(),
                headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(bad_origin_req, timeout=3)
            self.assertEqual(ctx.exception.code, 403)
        finally:
            server.shutdown()
            server.server_close()
            orch.shutdown()


if __name__ == "__main__":
    unittest.main()
