"""Dynamic local Ollama & Qwen model auto-detection.

Startup sequence:
1. Check whether Ollama CLI binary is installed.
2. Check whether the local Ollama HTTP service is running.
3. Retrieve available installed models dynamically via Ollama API.
4. Select the best installed local model using configurable priority:
   - Previously selected model (if still installed)
   - Qwen family model (dynamically discovered, never hardcoded)
   - First suitable locally installed model
   - Otherwise return actionable error instructions (no auto-download, no cloud fallback)
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ai.llm_client import BaseLLMProvider, LLMProviderError, LocalModelInfo


@dataclass(frozen=True)
class ModelDetectionResult:
    ollama_installed: bool
    ollama_binary_path: str | None
    service_running: bool
    service_version: str | None
    available_models: list[LocalModelInfo] = field(default_factory=list)
    selected_model: LocalModelInfo | None = None
    selection_reason: str = ""
    error_message: str | None = None
    instructions: list[str] = field(default_factory=list)


class ModelDetector:
    """Detects local Ollama availability and selects a locally installed model."""

    def __init__(
        self,
        provider: BaseLLMProvider,
        models_config: dict[str, Any],
    ) -> None:
        self._provider = provider
        selection_cfg = models_config.get("selection", {})
        self._priority: list[str] = list(
            selection_cfg.get("priority", ["previous", "qwen", "fallback"])
        )
        self._preferred_families: list[str] = [
            str(f).lower()
            for f in selection_cfg.get("preferred_families", ["qwen", "qwen2", "qwen2.5", "qwen3"])
        ]

    @staticmethod
    def find_ollama_binary() -> str | None:
        """Locate Ollama CLI on PATH or standard Windows installation path."""
        on_path = shutil.which("ollama")
        if on_path:
            return on_path

        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            win_default = Path(local_app_data) / "Programs" / "Ollama" / "ollama.exe"
            if win_default.exists():
                return str(win_default)
        return None

    def detect(self, previously_selected: str | None = None) -> ModelDetectionResult:
        """Run full local LLM detection without downloading any model."""
        binary_path = self.find_ollama_binary()
        ollama_installed = binary_path is not None

        service_running = self._provider.is_service_running()
        if not service_running:
            if not ollama_installed:
                return ModelDetectionResult(
                    ollama_installed=False,
                    ollama_binary_path=None,
                    service_running=False,
                    service_version=None,
                    error_message="Ollama does not appear to be installed and its local service is unreachable.",
                    instructions=[
                        "Install Ollama from https://ollama.com/download",
                        "Start Ollama (or run 'ollama serve' in a terminal).",
                        "Verify installed models with 'ollama list'.",
                    ],
                )

            return ModelDetectionResult(
                ollama_installed=True,
                ollama_binary_path=binary_path,
                service_running=False,
                service_version=None,
                error_message="Ollama is installed, but the local Ollama service is not running.",
                instructions=[
                    "Launch the Ollama desktop app or run 'ollama serve'.",
                    "Confirm the service responds on http://127.0.0.1:11434.",
                    "Run /status or restart Jarvis once Ollama is active.",
                ],
            )

        version = self._provider.get_service_version()
        try:
            available = self._provider.list_models()
        except LLMProviderError as exc:
            return ModelDetectionResult(
                ollama_installed=ollama_installed or True,
                ollama_binary_path=binary_path,
                service_running=True,
                service_version=version,
                error_message=f"Connected to Ollama, but failed to retrieve local models: {exc}",
                instructions=["Run 'ollama list' to verify your local Ollama model registry."],
            )

        if not available:
            return ModelDetectionResult(
                ollama_installed=ollama_installed or True,
                ollama_binary_path=binary_path,
                service_running=True,
                service_version=version,
                available_models=[],
                error_message="Ollama is running, but no local models are installed.",
                instructions=[
                    "Jarvis will NOT download models automatically to protect your bandwidth and disk.",
                    "Pull a lightweight Qwen model manually, e.g.: ollama pull qwen2.5:3b",
                    "Then restart Jarvis or run /model.",
                ],
            )

        selected, reason = self._choose_model(available, previously_selected)
        return ModelDetectionResult(
            ollama_installed=ollama_installed or True,
            ollama_binary_path=binary_path,
            service_running=True,
            service_version=version,
            available_models=available,
            selected_model=selected,
            selection_reason=reason,
        )

    def _choose_model(
        self,
        available: list[LocalModelInfo],
        previously_selected: str | None,
    ) -> tuple[LocalModelInfo, str]:
        """Select a local model following the configured priority rules."""
        for rule in self._priority:
            rule_lower = str(rule).lower()

            if rule_lower == "previous" and previously_selected:
                for model in available:
                    if model.name.lower() == previously_selected.lower():
                        return model, "Previously selected model"

            elif rule_lower == "qwen":
                qwen_candidates = [m for m in available if self._is_preferred_family(m)]
                if qwen_candidates:
                    # Prefer smaller footprint first on 6 GB RAM / 4 GB VRAM systems when multiple Qwen variants exist
                    qwen_candidates.sort(
                        key=lambda m: (m.size_bytes if m.size_bytes > 0 else float("inf"), m.name)
                    )
                    return qwen_candidates[0], "Auto-detected Qwen model"

            elif rule_lower == "fallback":
                return available[0], "First available local model"

        return available[0], "Default available local model"

    def _is_preferred_family(self, model: LocalModelInfo) -> bool:
        haystack = f"{model.name} {model.family}".lower()
        return any(token in haystack for token in self._preferred_families)
