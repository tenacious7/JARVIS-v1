"""Local wake-word detection interface using openWakeWord.

Configured for the future wake phrase: "Hey Jarvis".
Never downloads model weights automatically.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class VoiceComponentStatus:
    name: str
    engine: str
    enabled: bool
    ready: bool
    detail: str


class WakeWordDetector:
    """Optional local wake-word interface (openWakeWord, Apache-2.0)."""

    def __init__(self, config: dict[str, Any], project_root: Path) -> None:
        self.enabled: bool = bool(config.get("enabled", False))
        self.engine: str = str(config.get("engine", "openwakeword"))
        self.phrase: str = str(config.get("phrase", "Hey Jarvis"))
        self.threshold: float = float(config.get("threshold", 0.5))
        raw_path = str(config.get("model_path", "")).strip()
        self.model_path: Path | None = (
            (project_root / raw_path).resolve() if raw_path else None
        )

    @staticmethod
    def is_dependency_installed() -> bool:
        return importlib.util.find_spec("openwakeword") is not None

    def get_status(self) -> VoiceComponentStatus:
        if not self.enabled:
            return VoiceComponentStatus(
                name="wake_word",
                engine=self.engine,
                enabled=False,
                ready=False,
                detail=f"Disabled (configured wake phrase: '{self.phrase}')",
            )

        if not self.is_dependency_installed():
            return VoiceComponentStatus(
                name="wake_word",
                engine=self.engine,
                enabled=True,
                ready=False,
                detail="Package 'openwakeword' is not installed.",
            )

        if self.model_path is None or not self.model_path.exists():
            return VoiceComponentStatus(
                name="wake_word",
                engine=self.engine,
                enabled=True,
                ready=False,
                detail=f"Local wake-word model missing at: {self.model_path}",
            )

        return VoiceComponentStatus(
            name="wake_word",
            engine=self.engine,
            enabled=True,
            ready=True,
            detail=f"Ready for '{self.phrase}' ({self.model_path.name})",
        )
