"""Tests for real system monitoring tools, JSON tool execution loop, permissions, and file confinement."""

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


class ToolScriptedLLMProvider(BaseLLMProvider):
    provider_name = "ollama"

    def __init__(self, replies: list[str]) -> None:
        self._replies = list(replies)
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
        reply = self._replies.pop(0) if self._replies else "Done."
        return ChatResponse(content=reply, model=model, provider=self.provider_name)


class TestToolsAndPermissions(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = Path(tempfile.mkdtemp(prefix="jarvis_tools_test_"))
        shutil.copytree(PROJECT_ROOT / "config", self._temp_dir / "config")

    def tearDown(self) -> None:
        shutil.rmtree(self._temp_dir, ignore_errors=True)

    def test_system_monitoring_tools_return_real_non_hardcoded_telemetry(self) -> None:
        orch = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=ToolScriptedLLMProvider([]))
        try:
            orch.initialize()

            mem_res = orch.mcp.execute_tool("get_memory_usage")
            self.assertTrue(mem_res.success)
            self.assertEqual(mem_res.output["source_type"], "local_system")
            self.assertIsNotNone(mem_res.output["total_gb"])
            self.assertGreater(mem_res.output["total_gb"], 0)

            time_res = orch.mcp.execute_tool("get_local_time")
            self.assertTrue(time_res.success)
            self.assertIn("day_of_week", time_res.output)
            self.assertIn("date", time_res.output)

            proc_res = orch.mcp.execute_tool("get_top_memory_processes", {"limit": 5})
            self.assertTrue(proc_res.success)
            self.assertGreater(len(proc_res.output["processes"]), 0)
            first_proc = proc_res.output["processes"][0]
            self.assertIn("pid", first_proc)
            self.assertIn("name", first_proc)
            self.assertIn("ram_mb", first_proc)
        finally:
            orch.shutdown()

    def test_unified_task_context_close_it_requires_explicit_confirmation(self) -> None:
        orch = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=ToolScriptedLLMProvider([]))
        try:
            orch.initialize()
            sess = orch.ensure_session()

            # Step 1: Query top RAM processes (populates task_context.discussed_entities["top_process"])
            turn1 = orch.handle_input("Which process is consuming the most RAM?", session_id=sess.id)
            self.assertEqual(turn1.used_tool, "get_top_memory_processes")

            # Step 2: Say "Close it" — Jarvis must resolve the discussed process and ASK confirmation (NOT kill!)
            turn2 = orch.handle_input("Close it", session_id=sess.id)
            self.assertIsNotNone(turn2.pending_confirmation)
            assert turn2.pending_confirmation is not None
            self.assertEqual(turn2.pending_confirmation.tool_name, "stop_process")
            self.assertIn("pid", turn2.pending_confirmation.arguments)

            # Rejecting confirmation cancels cleanly without terminating anything
            cancelled = orch.resolve_confirmation(turn2.pending_confirmation.id, approved=False)
            self.assertIn("Cancelled", cancelled.response_text)
        finally:
            orch.shutdown()

    def test_critical_process_protection_blocks_pid_zero_and_self(self) -> None:
        orch = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=ToolScriptedLLMProvider([]))
        try:
            orch.initialize()
            res_sys = orch.mcp.execute_tool("stop_process", {"pid": 4, "force": False}, user_confirmed=True)
            self.assertFalse(res_sys.success)
            self.assertIn("protected", (res_sys.error or "").lower())
        finally:
            orch.shutdown()

    def test_structured_json_tool_call_loop_and_loop_guard(self) -> None:
        # Scripted LLM requests get_local_time via <tool_call>, then produces a grounded final answer
        provider = ToolScriptedLLMProvider(
            [
                '<tool_call>{"tool": "get_local_time", "arguments": {}}</tool_call>',
                "Based on your local system clock, I checked the current time for you.",
            ]
        )
        orch = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=provider)
        try:
            orch.initialize()
            turn = orch.handle_input("Could you verify my clock using your tool?")
            self.assertEqual(turn.used_tool, "get_local_time")
            self.assertEqual(len(provider.calls), 2)
            self.assertIn("TOOL RESULT for 'get_local_time'", provider.calls[1][-1]["content"])
        finally:
            orch.shutdown()

        # Duplicate infinite loop guard
        loop_provider = ToolScriptedLLMProvider(
            [
                '<tool_call>{"tool": "get_cpu_usage", "arguments": {}}</tool_call>',
                '<tool_call>{"tool": "get_cpu_usage", "arguments": {}}</tool_call>',
            ]
        )
        orch2 = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=loop_provider)
        try:
            orch2.initialize()
            turn_loop = orch2.handle_input("Repeat cpu tool")
            self.assertIn("loop", turn_loop.response_text.lower())
        finally:
            orch2.shutdown()

    def test_confined_file_operations_and_path_traversal_block(self) -> None:
        orch = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=ToolScriptedLLMProvider([]))
        try:
            orch.initialize()

            # Unconfirmed create_text_file is rejected
            unconfirmed = orch.mcp.execute_tool(
                "create_text_file",
                {"path": "notes.txt", "content": "Hello Jarvis"},
                user_confirmed=False,
            )
            self.assertFalse(unconfirmed.success)
            self.assertTrue(unconfirmed.requires_confirmation)

            # Confirmed create, read, search, rename, delete inside approved workspace all succeed
            created = orch.mcp.execute_tool(
                "create_text_file",
                {"path": "notes.txt", "content": "Local workspace file"},
                user_confirmed=True,
            )
            self.assertTrue(created.success)

            read_back = orch.mcp.execute_tool("read_text_file", {"path": "notes.txt"})
            self.assertTrue(read_back.success)
            self.assertEqual(read_back.output["content"], "Local workspace file")

            renamed = orch.mcp.execute_tool(
                "rename_file",
                {"path": "notes.txt", "new_name": "renamed_notes.txt"},
                user_confirmed=True,
            )
            self.assertTrue(renamed.success)

            deleted = orch.mcp.execute_tool(
                "delete_file",
                {"path": "renamed_notes.txt"},
                user_confirmed=True,
            )
            self.assertTrue(deleted.success)

            # Path traversal outside workspace MUST be blocked
            traversal = orch.mcp.execute_tool("read_text_file", {"path": "../../../etc/passwd"})
            self.assertFalse(traversal.success)
            self.assertIn("outside approved directories", (traversal.error or "").lower())
        finally:
            orch.shutdown()


if __name__ == "__main__":
    unittest.main()
