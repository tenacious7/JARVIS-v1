"""Local Ollama REST API provider with NDJSON streaming and cooperative cancellation.

Uses httpx when installed and transparently falls back to Python's stdlib
urllib.request so Jarvis remains operational in minimal environments.
Never pulls/downloads models automatically and never falls back to cloud APIs.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Iterator

from ai.llm_client import (
    BaseLLMProvider,
    ChatResponse,
    LLMProviderError,
    LocalModelInfo,
    StreamChunk,
)

try:
    import httpx  # type: ignore
except ImportError:
    httpx = None  # type: ignore


class OllamaProvider(BaseLLMProvider):
    """Connects to the local Ollama daemon via HTTP."""

    provider_name = "ollama"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        connect_timeout: float = 3.0,
        request_timeout: float = 120.0,
        default_options: dict[str, Any] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.connect_timeout = connect_timeout
        self.request_timeout = request_timeout
        self.default_options = dict(default_options or {})
        self._http_client: Any = (
            httpx.Client(
                base_url=self.base_url,
                timeout=httpx.Timeout(request_timeout, connect=connect_timeout),
            )
            if httpx is not None
            else None
        )

    def close(self) -> None:
        if self._http_client is not None:
            try:
                self._http_client.close()
            except Exception:
                pass
            self._http_client = None

    def set_temperature(self, temperature: float) -> None:
        clamped = max(0.0, min(2.0, float(temperature)))
        self.default_options["temperature"] = round(clamped, 2)

    def get_temperature(self) -> float:
        return float(self.default_options.get("temperature", 0.7))

    def _http_get_json(self, path: str, timeout: float) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        if self._http_client is not None:
            try:
                response = self._http_client.get(path, timeout=timeout)
                response.raise_for_status()
                return response.json()
            except Exception as exc:
                raise LLMProviderError(f"Ollama GET {path} failed: {exc}") from exc

        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_bytes = resp.read()
                return json.loads(raw_bytes.decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            raise LLMProviderError(f"Ollama GET {path} failed: {exc}") from exc

    def _http_post_json(
        self,
        path: str,
        payload: dict[str, Any],
        timeout: float,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        if self._http_client is not None:
            try:
                response = self._http_client.post(path, json=payload, timeout=timeout)
                response.raise_for_status()
                return response.json()
            except Exception as exc:
                raise LLMProviderError(f"Ollama POST {path} failed: {exc}") from exc

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_bytes = resp.read()
                return json.loads(raw_bytes.decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            raise LLMProviderError(f"Ollama POST {path} failed: {exc}") from exc

    def is_service_running(self) -> bool:
        try:
            self._http_get_json("/api/tags", timeout=self.connect_timeout)
            return True
        except LLMProviderError:
            return False

    def get_service_version(self) -> str | None:
        try:
            data = self._http_get_json("/api/version", timeout=self.connect_timeout)
            version = data.get("version")
            return str(version) if version else None
        except LLMProviderError:
            return None

    def list_models(self) -> list[LocalModelInfo]:
        data = self._http_get_json("/api/tags", timeout=self.connect_timeout)
        raw_models = data.get("models", [])
        models: list[LocalModelInfo] = []
        for entry in raw_models:
            name = str(entry.get("name") or entry.get("model") or "").strip()
            if not name:
                continue
            details = entry.get("details") or {}
            models.append(
                LocalModelInfo(
                    name=name,
                    size_bytes=int(entry.get("size") or 0),
                    parameter_size=str(details.get("parameter_size") or ""),
                    quantization=str(details.get("quantization_level") or ""),
                    family=str(details.get("family") or ""),
                    modified_at=str(entry.get("modified_at") or ""),
                )
            )
        return models

    def _build_chat_payload(
        self,
        model: str,
        messages: list[dict[str, Any]],
        options: dict[str, Any] | None,
        stream: bool,
    ) -> dict[str, Any]:
        merged_options = dict(self.default_options)
        if options:
            merged_options.update(options)

        keep_alive = merged_options.pop("keep_alive", "5m")

        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": stream,
            "keep_alive": keep_alive,
        }
        if merged_options:
            payload["options"] = merged_options
        return payload

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        options: dict[str, Any] | None = None,
    ) -> ChatResponse:
        payload = self._build_chat_payload(model, messages, options, stream=False)

        started = time.perf_counter()
        data = self._http_post_json("/api/chat", payload=payload, timeout=self.request_timeout)
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)

        message_obj = data.get("message") or {}
        content = str(message_obj.get("content") or "").strip()

        return ChatResponse(
            content=content,
            model=str(data.get("model") or model),
            provider=self.provider_name,
            latency_ms=elapsed_ms,
            prompt_tokens=int(data.get("prompt_eval_count") or 0),
            completion_tokens=int(data.get("eval_count") or 0),
            raw=data,
        )

    def chat_stream(
        self,
        model: str,
        messages: list[dict[str, Any]],
        options: dict[str, Any] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[StreamChunk]:
        """Stream NDJSON response tokens from Ollama /api/chat."""
        payload = self._build_chat_payload(model, messages, options, stream=True)
        url = f"{self.base_url}/api/chat"

        if self._http_client is not None:
            try:
                with self._http_client.stream("POST", "/api/chat", json=payload, timeout=self.request_timeout) as response:
                    response.raise_for_status()
                    for raw_line in response.iter_lines():
                        if cancel_event and cancel_event.is_set():
                            yield StreamChunk(delta="", done=True, model=model)
                            return
                        line = raw_line.strip()
                        if not line:
                            continue
                        chunk_data = json.loads(line)
                        msg = chunk_data.get("message") or {}
                        yield StreamChunk(
                            delta=str(msg.get("content") or ""),
                            done=bool(chunk_data.get("done", False)),
                            model=str(chunk_data.get("model") or model),
                            prompt_tokens=int(chunk_data.get("prompt_eval_count") or 0),
                            completion_tokens=int(chunk_data.get("eval_count") or 0),
                        )
                        if chunk_data.get("done"):
                            return
            except Exception as exc:
                raise LLMProviderError(f"Ollama streaming /api/chat failed: {exc}") from exc
            return

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.request_timeout) as resp:
                for raw_bytes in resp:
                    if cancel_event and cancel_event.is_set():
                        yield StreamChunk(delta="", done=True, model=model)
                        return
                    line = raw_bytes.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    chunk_data = json.loads(line)
                    msg = chunk_data.get("message") or {}
                    yield StreamChunk(
                        delta=str(msg.get("content") or ""),
                        done=bool(chunk_data.get("done", False)),
                        model=str(chunk_data.get("model") or model),
                        prompt_tokens=int(chunk_data.get("prompt_eval_count") or 0),
                        completion_tokens=int(chunk_data.get("eval_count") or 0),
                    )
                    if chunk_data.get("done"):
                        return
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            raise LLMProviderError(f"Ollama streaming /api/chat failed: {exc}") from exc
