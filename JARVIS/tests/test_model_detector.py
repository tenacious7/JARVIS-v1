"""Unit tests for dynamic Ollama & Qwen model auto-detection."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ai.llm_client import BaseLLMProvider, ChatResponse, LocalModelInfo
from core.model_detector import ModelDetector


class FakeLocalProvider(BaseLLMProvider):
    provider_name = "ollama"

    def __init__(
        self,
        running: bool = True,
        version: str | None = "0.5.7",
        models: list[LocalModelInfo] | None = None,
    ) -> None:
        self._running = running
        self._version = version
        self._models = list(models or [])

    def is_service_running(self) -> bool:
        return self._running

    def get_service_version(self) -> str | None:
        return self._version

    def list_models(self) -> list[LocalModelInfo]:
        return list(self._models)

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        options: dict[str, Any] | None = None,
    ) -> ChatResponse:
        return ChatResponse(content="ok", model=model, provider=self.provider_name)


class TestModelDetector(unittest.TestCase):
    def setUp(self) -> None:
        self.models_config = {
            "selection": {
                "priority": ["previous", "qwen", "fallback"],
                "preferred_families": ["qwen", "qwen2", "qwen2.5", "qwen3"],
            }
        }

    def test_selects_qwen_model_dynamically_without_hardcoding(self) -> None:
        provider = FakeLocalProvider(
            models=[
                LocalModelInfo(name="llama3.2:3b", size_bytes=2_000_000_000, family="llama"),
                LocalModelInfo(name="qwen2.5:3b-instruct-q4_K_M", size_bytes=1_900_000_000, family="qwen2"),
                LocalModelInfo(name="qwen2.5:7b", size_bytes=4_700_000_000, family="qwen2"),
            ]
        )
        detector = ModelDetector(provider=provider, models_config=self.models_config)
        with patch.object(ModelDetector, "find_ollama_binary", return_value="/usr/bin/ollama"):
            result = detector.detect()

        self.assertTrue(result.service_running)
        self.assertIsNotNone(result.selected_model)
        assert result.selected_model is not None
        # Should pick the smaller Qwen model first for 6 GB RAM / 4 GB VRAM safety
        self.assertEqual(result.selected_model.name, "qwen2.5:3b-instruct-q4_K_M")
        self.assertEqual(result.selection_reason, "Auto-detected Qwen model")

    def test_prioritizes_previously_selected_model_when_installed(self) -> None:
        provider = FakeLocalProvider(
            models=[
                LocalModelInfo(name="mistral:7b", size_bytes=4_100_000_000, family="llama"),
                LocalModelInfo(name="qwen2.5:3b", size_bytes=1_900_000_000, family="qwen2"),
            ]
        )
        detector = ModelDetector(provider=provider, models_config=self.models_config)
        with patch.object(ModelDetector, "find_ollama_binary", return_value="/usr/bin/ollama"):
            result = detector.detect(previously_selected="mistral:7b")

        assert result.selected_model is not None
        self.assertEqual(result.selected_model.name, "mistral:7b")
        self.assertEqual(result.selection_reason, "Previously selected model")

    def test_falls_back_to_first_local_model_when_no_qwen_present(self) -> None:
        provider = FakeLocalProvider(
            models=[
                LocalModelInfo(name="phi3:mini", size_bytes=2_200_000_000, family="phi3"),
            ]
        )
        detector = ModelDetector(provider=provider, models_config=self.models_config)
        with patch.object(ModelDetector, "find_ollama_binary", return_value="/usr/bin/ollama"):
            result = detector.detect()

        assert result.selected_model is not None
        self.assertEqual(result.selected_model.name, "phi3:mini")
        self.assertEqual(result.selection_reason, "First available local model")

    def test_handles_ollama_service_not_running_gracefully(self) -> None:
        provider = FakeLocalProvider(running=False)
        detector = ModelDetector(provider=provider, models_config=self.models_config)
        with patch.object(ModelDetector, "find_ollama_binary", return_value="C:\\Users\\User\\AppData\\Local\\Programs\\Ollama\\ollama.exe"):
            result = detector.detect()

        self.assertTrue(result.ollama_installed)
        self.assertFalse(result.service_running)
        self.assertIsNone(result.selected_model)
        self.assertIn("not running", (result.error_message or "").lower())
        self.assertTrue(len(result.instructions) > 0)

    def test_handles_zero_installed_models_without_downloading(self) -> None:
        provider = FakeLocalProvider(running=True, models=[])
        detector = ModelDetector(provider=provider, models_config=self.models_config)
        with patch.object(ModelDetector, "find_ollama_binary", return_value="/usr/bin/ollama"):
            result = detector.detect()

        self.assertTrue(result.service_running)
        self.assertIsNone(result.selected_model)
        self.assertIn("no local models", (result.error_message or "").lower())


if __name__ == "__main__":
    unittest.main()
