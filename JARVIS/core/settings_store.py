"""Local JSON persistence for user-configurable Jarvis GUI and runtime settings."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_USER_SETTINGS: dict[str, Any] = {
    "model": {
        "temperature": 0.7,
        "response_preference": "balanced",  # concise | balanced | detailed
    },
    "voice": {
        "enabled": False,
        "stt_enabled": False,
        "tts_enabled": False,
        "auto_speak_responses": False,
        "wake_word_enabled": False,
        "continuous_listening": False,
        "input_device_index": None,
        "output_device_index": None,
        "stt_model_path": "data/models/whisper/ggml-base.en.bin",
        "stt_previous_model_path": "data/models/whisper/ggml-tiny.en.bin",
        "tts_voice_path": "data/models/piper/en_US-lessac-medium.onnx",
        "speech_speed": 1.0,
    },
    "memory": {
        "max_context_messages": 16,
        "allow_cross_session_recall": True,
    },
    "tools": {
        "internet_search_enabled": True,
    },
    "startup": {
        "open_browser_on_launch": True,
        "default_mode": "gui",  # gui | cli
        "port": 8765,
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], val)
        else:
            merged[key] = val
    return merged


class UserSettingsStore:
    """Reads and writes persisted user preferences to data/user_settings.json."""

    def __init__(self, file_path: Path) -> None:
        self.file_path = file_path.resolve()

    def load(self) -> dict[str, Any]:
        if not self.file_path.exists():
            return _deep_merge(DEFAULT_USER_SETTINGS, {})
        try:
            raw = json.loads(self.file_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return _deep_merge(DEFAULT_USER_SETTINGS, raw)
        except (OSError, json.JSONDecodeError):
            pass
        return _deep_merge(DEFAULT_USER_SETTINGS, {})

    def save(self, updates: dict[str, Any]) -> dict[str, Any]:
        current = self.load()
        merged = _deep_merge(current, updates)
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        self.file_path.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        return merged
