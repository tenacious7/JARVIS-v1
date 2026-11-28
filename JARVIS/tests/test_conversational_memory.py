"""Comprehensive tests for Jarvis conversational memory, reference resolution, and FTS5 recall."""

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


class CapturingLLMProvider(BaseLLMProvider):
    """Records exact messages sent to the LLM so tests verify real context injection."""

    provider_name = "ollama"

    def __init__(self, scripted_replies: list[str] | None = None) -> None:
        self.recorded_calls: list[list[dict[str, Any]]] = []
        self._replies = list(scripted_replies or [])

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
        self.recorded_calls.append(list(messages))
        reply = self._replies.pop(0) if self._replies else "Acknowledged."
        return ChatResponse(content=reply, model=model, provider=self.provider_name)


class TestConversationalMemory(unittest.TestCase):
    def setUp(self) -> None:
        self._temp_dir = Path(tempfile.mkdtemp(prefix="jarvis_mem_test_"))
        shutil.copytree(PROJECT_ROOT / "config", self._temp_dir / "config")

    def tearDown(self) -> None:
        shutil.rmtree(self._temp_dir, ignore_errors=True)

    def test_try_again_resolves_original_earlier_question(self) -> None:
        provider = CapturingLLMProvider(
            scripted_replies=[
                "I couldn't retrieve the requested information.",
                "Python is a high-level general-purpose programming language created by Guido van Rossum.",
            ]
        )
        orch = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=provider)
        try:
            orch.initialize()
            orch.handle_input("Find information about the Python programming language.")
            orch.handle_input("Try again. Check the information I asked about earlier.")

            self.assertEqual(len(provider.recorded_calls), 2)
            second_call = provider.recorded_calls[1]
            system_msg = second_call[0]["content"]
            # Must contain both the prior conversation history AND resolved reference to Python
            self.assertIn("Python programming language", system_msg)
            self.assertTrue(
                any("Python programming language" in m["content"] for m in second_call[1:] if m["role"] == "user")
            )
        finally:
            orch.shutdown()

    def test_explain_second_one_extracts_item_from_previous_assistant_response(self) -> None:
        provider = CapturingLLMProvider(
            scripted_replies=[
                (
                    "Here are three suggestions to optimize your PC:\n"
                    "1. Disable unnecessary startup programs in Task Manager.\n"
                    "2. Limit browser tabs and background hardware acceleration to free VRAM.\n"
                    "3. Keep Windows power plan balanced for thermal efficiency."
                ),
                "Limiting browser tabs frees both system RAM and GPU VRAM on a 4 GB card.",
            ]
        )
        orch = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=provider)
        try:
            orch.initialize()
            orch.handle_input("Find the best way to optimize my PC.")
            orch.handle_input("Explain the second one.")

            second_call = provider.recorded_calls[1]
            system_msg = second_call[0]["content"]
            self.assertIn("item #2", system_msg)
            self.assertIn("Limit browser tabs", system_msg)
        finally:
            orch.shutdown()

    def test_remembers_explicit_user_fact_across_turns(self) -> None:
        provider = CapturingLLMProvider(
            scripted_replies=[
                "Understood.",
                "You use Qwen 2.5 3B.",
            ]
        )
        orch = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=provider)
        try:
            orch.initialize()
            orch.handle_input("My preferred model is Qwen 2.5 3B.")
            orch.handle_input("Which model did I tell you I use?")

            facts = orch.memory.list_facts()
            self.assertTrue(any(f.fact_key == "preferred_model" and "Qwen 2.5 3B" in f.fact_value for f in facts))

            second_call = provider.recorded_calls[1]
            self.assertIn("Qwen 2.5 3B", second_call[0]["content"])
        finally:
            orch.shutdown()

    def test_continue_earlier_task_preserves_prior_question_and_reply(self) -> None:
        provider = CapturingLLMProvider(
            scripted_replies=[
                "Step 1: Initialize your SQLite database.",
                "Step 2: Create the messages table with foreign keys.",
            ]
        )
        orch = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=provider)
        try:
            orch.initialize()
            orch.handle_input("Walk me through designing a local SQLite schema.")
            orch.handle_input("Continue")

            second_call = provider.recorded_calls[1]
            system_msg = second_call[0]["content"]
            self.assertIn("RESOLVED CONTEXT REFERENCE", system_msg)
            self.assertIn("SQLite schema", system_msg)
        finally:
            orch.shutdown()

    def test_retrieves_from_older_conversation_without_mixing_normal_chat(self) -> None:
        provider = CapturingLLMProvider(
            scripted_replies=[
                "Saved your project codename.",
                "Let's discuss cooking pasta.",
                "In your earlier conversation, you mentioned Project Helios.",
            ]
        )
        orch = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=provider)
        try:
            orch.initialize()
            sess_a = orch.memory.create_session(title="Project Planning")
            sess_b = orch.memory.create_session(title="Cooking")

            orch.handle_input("Our solar robotics project codename is Project Helios.", session_id=sess_a.id)

            # Switch to Session B with an unrelated message — must NOT leak Session A messages into history
            orch.handle_input("How long should I boil spaghetti?", session_id=sess_b.id)
            call_b1 = provider.recorded_calls[1]
            non_system_b1 = " ".join(m["content"] for m in call_b1[1:])
            self.assertNotIn("Project Helios", non_system_b1)

            # Now explicitly ask about an earlier conversation topic from Session B -> FTS5 recalls Session A cleanly
            orch.handle_input(
                "Remember what I told you earlier about the solar robotics codename?",
                session_id=sess_b.id,
            )
            call_b2 = provider.recorded_calls[2]
            self.assertIn("Project Helios", call_b2[0]["content"])
            # Non-system turns still strictly belong to Session B only
            non_system_b2 = " ".join(m["content"] for m in call_b2[1:])
            self.assertNotIn("Our solar robotics project codename", non_system_b2)
        finally:
            orch.shutdown()

    def test_maintains_chronological_message_ordering_and_handles_empty_history(self) -> None:
        provider = CapturingLLMProvider(scripted_replies=["First reply", "Second reply", "Fresh reply"])
        orch = JarvisOrchestrator(project_root=self._temp_dir, llm_provider=provider)
        try:
            orch.initialize()
            sess = orch.memory.create_session(title="Ordered Session")
            orch.handle_input("Message one", session_id=sess.id)
            orch.handle_input("Message two", session_id=sess.id)

            msgs = orch.memory.get_all_messages(sess.id)
            self.assertEqual([m.content for m in msgs], ["Message one", "First reply", "Message two", "Second reply"])
            self.assertEqual([m.role for m in msgs], ["user", "assistant", "user", "assistant"])

            # Empty brand-new session handles follow-up safely without crashing or fabricating memories
            empty_sess = orch.memory.create_session(title="Empty Session")
            orch.handle_input("What did I ask earlier?", session_id=empty_sess.id)
            call_empty = provider.recorded_calls[2]
            self.assertIn("Never invent or fabricate memories", call_empty[0]["content"])
            self.assertEqual(len(call_empty), 2)  # system + single user message
        finally:
            orch.shutdown()


if __name__ == "__main__":
    unittest.main()
