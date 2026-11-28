"""Integration tests for Jarvis Phase 1 initialization, memory, MCP tools, and security."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ai.llm_client import BaseLLMProvider, ChatResponse, LocalModelInfo
from core.orchestrator import JarvisOrchestrator
from mcp.tool_registry import ToolDefinition
from security.permission_manager import PermissionTier


class MockQwenProvider(BaseLLMProvider):
    provider_name = "ollama"

    def __init__(self, running: bool = True) -> None:
        self._running = running
        self.last_messages: list[dict[str, Any]] = []

    def is_service_running(self) -> bool:
        return self._running

    def get_service_version(self) -> str | None:
        return "0.5.7" if self._running else None

    def list_models(self) -> list[LocalModelInfo]:
        if not self._running:
            return []
        return [
            LocalModelInfo(
                name="qwen2.5:3b",
                size_bytes=1_950_000_000,
                parameter_size="3B",
                quantization="Q4_K_M",
                family="qwen2",
            )
        ]

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        options: dict[str, Any] | None = None,
    ) -> ChatResponse:
        self.last_messages = list(messages)
        user_msg = messages[-1]["content"] if messages else ""
        return ChatResponse(
            content=f"Hello! I received: {user_msg}",
            model=model,
            provider=self.provider_name,
            latency_ms=42.5,
        )


class TestJarvisInitializationAndCore(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = Path(tempfile.mkdtemp(prefix="jarvis_test_"))
        shutil.copytree(PROJECT_ROOT / "config", self._temp_dir / "config")

    def tearDown(self) -> None:
        shutil.rmtree(self._temp_dir, ignore_errors=True)

    def test_orchestrator_initializes_and_runs_local_chat_with_sqlite_persistence(self) -> None:
        provider = MockQwenProvider(running=True)
        orchestrator = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=provider)
        try:
            report = orchestrator.initialize()
            self.assertTrue(report.ollama_connected)
            self.assertIn("qwen2.5:3b", report.model_status_label)
            self.assertIn("Not configured", report.voice_status_label)
            self.assertIn("Initialized", report.mcp_status_label)

            turn = orchestrator.handle_input("Hello Jarvis")
            self.assertFalse(turn.should_exit)
            self.assertEqual(turn.model_name, "qwen2.5:3b")
            self.assertIn("Hello Jarvis", turn.response_text)

            # Verify SQLite persistence and keyword retrieval
            assert orchestrator.current_session is not None
            saved = orchestrator.memory.get_recent_messages(orchestrator.current_session.id)
            self.assertEqual(len(saved), 2)
            self.assertEqual(saved[0].role, "user")
            self.assertEqual(saved[1].role, "assistant")

            hits = orchestrator.retriever.search_keyword("Hello Jarvis")
            self.assertGreaterEqual(len(hits), 1)
        finally:
            orchestrator.shutdown()

    def test_text_mode_survives_when_ollama_offline(self) -> None:
        provider = MockQwenProvider(running=False)
        orchestrator = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=provider)
        try:
            report = orchestrator.initialize()
            self.assertFalse(report.ollama_connected)

            # Slash commands and read-only tools still operate gracefully without crashing
            help_turn = orchestrator.handle_input("/help")
            self.assertIn("/status", help_turn.response_text)

            voice_turn = orchestrator.handle_input("/voice")
            self.assertIn("Hey Jarvis", voice_turn.response_text)

            chat_turn = orchestrator.handle_input("Hi")
            self.assertIn("not currently connected", chat_turn.response_text.lower())
        finally:
            orchestrator.shutdown()

    def test_mcp_security_blocks_forbidden_and_unconfirmed_tools(self) -> None:
        provider = MockQwenProvider(running=True)
        orchestrator = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=provider)
        try:
            orchestrator.initialize()

            # Read-only built-in tool succeeds
            ok_result = orchestrator.mcp.execute_tool("get_local_time")
            self.assertTrue(ok_result.success)
            self.assertIn("local_time", ok_result.output)

            # Forbidden shell tool is rejected even if registered
            orchestrator.mcp.register_tool(
                ToolDefinition(
                    name="shell_execute",
                    description="Disallowed arbitrary shell execution",
                    parameters={"cmd": {"type": "string", "required": True}},
                    permission_tier=PermissionTier.FORBIDDEN,
                    handler=lambda args: {"ran": args["cmd"]},
                )
            )
            blocked = orchestrator.mcp.execute_tool("shell_execute", {"cmd": "dir"})
            self.assertFalse(blocked.success)
            self.assertIn("forbidden", (blocked.error or "").lower())

            # Tool requiring confirmation is blocked unless explicitly confirmed
            orchestrator.mcp.register_tool(
                ToolDefinition(
                    name="desktop_launch_app",
                    description="Launch desktop app",
                    parameters={"app_name": {"type": "string", "required": True}},
                    permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                    handler=lambda args: {"launched": args["app_name"]},
                )
            )
            unconfirmed = orchestrator.mcp.execute_tool("desktop_launch_app", {"app_name": "notepad"})
            self.assertFalse(unconfirmed.success)
            self.assertTrue(unconfirmed.requires_confirmation)

            # Shell metacharacter injection in arguments is rejected even with confirmation
            injected = orchestrator.mcp.execute_tool(
                "desktop_launch_app",
                {"app_name": "notepad && whoami"},
                user_confirmed=True,
            )
            self.assertFalse(injected.success)
            self.assertIn("metacharacters", (injected.error or "").lower())
        finally:
            orchestrator.shutdown()


if __name__ == "__main__":
    unittest.main()
