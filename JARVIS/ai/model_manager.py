"""Runtime local model manager with streaming, temperature, and persistence support."""

from __future__ import annotations

import threading
from typing import Any, Iterator

from ai.llm_client import ChatResponse, LLMClient, LLMProviderError, LocalModelInfo, StreamChunk
from core.config_loader import ConfigLoader
from core.model_detector import ModelDetectionResult, ModelDetector


class ModelManager:
    """Manages active local LLM discovery, selection, temperature, and chat invocation."""

    def __init__(
        self,
        llm_client: LLMClient,
        models_config: dict[str, Any],
        config_loader: ConfigLoader,
        selected_model_file: str,
    ) -> None:
        self._client = llm_client
        self._models_config = models_config
        self._config_loader = config_loader
        self._selected_model_file = selected_model_file
        self._detector = ModelDetector(
            provider=llm_client.provider,
            models_config=models_config,
        )
        self._last_detection: ModelDetectionResult | None = None
        self._active_model: LocalModelInfo | None = None
        ollama_opts = models_config.get("providers", {}).get("ollama", {}).get("options", {})
        self._temperature: float = float(ollama_opts.get("temperature", 0.7))

    @property
    def active_model(self) -> LocalModelInfo | None:
        return self._active_model

    @property
    def last_detection(self) -> ModelDetectionResult | None:
        return self._last_detection

    @property
    def temperature(self) -> float:
        return self._temperature

    def set_temperature(self, value: float) -> float:
        self._temperature = round(max(0.0, min(2.0, float(value))), 2)
        if hasattr(self._client.provider, "set_temperature"):
            self._client.provider.set_temperature(self._temperature)
        return self._temperature

    @property
    def is_ready(self) -> bool:
        return self._active_model is not None and bool(
            self._last_detection and self._last_detection.service_running
        )

    def detect_and_select(self) -> ModelDetectionResult:
        """Run startup auto-detection and persist selected local model."""
        previously_selected = self._config_loader.load_selected_model(self._selected_model_file)
        result = self._detector.detect(previously_selected=previously_selected)
        self._last_detection = result
        self._active_model = result.selected_model

        if result.selected_model is not None:
            self._config_loader.save_selected_model(
                self._selected_model_file,
                result.selected_model.name,
            )
        return result

    def list_available_models(self) -> list[LocalModelInfo]:
        if not self._client.health_check():
            return []
        return self._client.list_models()

    def select_model(self, model_name: str) -> tuple[bool, str]:
        """Switch to another ALREADY INSTALLED local model without downloading."""
        available = self.list_available_models()
        if not available:
            return False, "No local models available (Ollama service may not be running)."

        target = model_name.strip().lower()
        for candidate in available:
            if candidate.name.lower() == target:
                self._active_model = candidate
                self._config_loader.save_selected_model(self._selected_model_file, candidate.name)
                return True, f"Active model switched to '{candidate.name}'."

        names = ", ".join(m.name for m in available)
        return (
            False,
            f"Model '{model_name}' is not installed locally. "
            f"Jarvis does not download models automatically. Installed models: {names}",
        )

    def chat(
        self,
        messages: list[dict[str, Any]],
        options: dict[str, Any] | None = None,
    ) -> ChatResponse:
        if self._active_model is None:
            raise LLMProviderError(
                "No local model is currently selected. Start Ollama and refresh models."
            )
        merged = {"temperature": self._temperature}
        if options:
            merged.update(options)
        return self._client.chat(model=self._active_model.name, messages=messages, options=merged)

    def chat_stream(
        self,
        messages: list[dict[str, Any]],
        options: dict[str, Any] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[StreamChunk]:
        if self._active_model is None:
            raise LLMProviderError(
                "No local model is currently selected. Start Ollama and refresh models."
            )
        merged = {"temperature": self._temperature}
        if options:
            merged.update(options)
        return self._client.chat_stream(
            model=self._active_model.name,
            messages=messages,
            options=merged,
            cancel_event=cancel_event,
        )
