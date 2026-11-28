"""Modular local LLM provider interface with streaming and cooperative stop support.

Architecturally inspired by OpenJarvis's InferenceEngine ABC (Apache-2.0),
adapted strictly for local-only providers (Ollama today; LM Studio / llama.cpp later).
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Iterator


class LLMProviderError(RuntimeError):
    """Raised when a local LLM provider encounters a connection or inference error."""


@dataclass(frozen=True)
class LocalModelInfo:
    """Metadata describing a locally installed model discovered dynamically."""

    name: str
    size_bytes: int = 0
    parameter_size: str = ""
    quantization: str = ""
    family: str = ""
    modified_at: str = ""

    @property
    def size_gb(self) -> float:
        if self.size_bytes <= 0:
            return 0.0
        return round(self.size_bytes / (1024 ** 3), 2)


@dataclass(frozen=True)
class ChatResponse:
    """Structured response returned by a local LLM provider."""

    content: str
    model: str
    provider: str
    latency_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    stopped: bool = False
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StreamChunk:
    """Single streaming token delta from a local LLM provider."""

    delta: str
    done: bool = False
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0


class BaseLLMProvider(ABC):
    """Abstract base class for local-only inference backends."""

    provider_name: str = "base"

    @abstractmethod
    def is_service_running(self) -> bool:
        """Return True if the local inference service responds to health checks."""

    @abstractmethod
    def get_service_version(self) -> str | None:
        """Return provider version string if available."""

    @abstractmethod
    def list_models(self) -> list[LocalModelInfo]:
        """Dynamically list locally installed models without downloading anything."""

    @abstractmethod
    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        options: dict[str, Any] | None = None,
    ) -> ChatResponse:
        """Generate a chat completion using an already-installed local model."""

    def chat_stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        options: dict[str, Any] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[StreamChunk]:
        """Stream chat tokens; defaults to yielding a single chunk from chat()."""
        response = self.chat(model=model, messages=messages, options=options)
        if cancel_event and cancel_event.is_set():
            yield StreamChunk(delta="", done=True, model=response.model)
            return
        yield StreamChunk(
            delta=response.content,
            done=True,
            model=response.model,
            prompt_tokens=response.prompt_tokens,
            completion_tokens=response.completion_tokens,
        )


class LLMClient:
    """Unified facade isolating the orchestrator from provider-specific details."""

    def __init__(self, provider: BaseLLMProvider) -> None:
        self._provider = provider

    @property
    def provider(self) -> BaseLLMProvider:
        return self._provider

    @property
    def provider_name(self) -> str:
        return self._provider.provider_name

    def health_check(self) -> bool:
        return self._provider.is_service_running()

    def list_models(self) -> list[LocalModelInfo]:
        return self._provider.list_models()

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        options: dict[str, Any] | None = None,
    ) -> ChatResponse:
        return self._provider.chat(model=model, messages=messages, options=options)

    def chat_stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        options: dict[str, Any] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[StreamChunk]:
        return self._provider.chat_stream(
            model=model,
            messages=messages,
            options=options,
            cancel_event=cancel_event,
        )
