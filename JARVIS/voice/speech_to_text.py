"""Local offline Speech-to-Text interface for Whisper.cpp.

Supports configuring a local whisper.cpp binary and GGML model path
without downloading weights automatically.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

from voice.wake_word import VoiceComponentStatus


class WhisperCppSTT:
    """Offline Speech-to-Text adapter targeting local whisper.cpp (MIT)."""

    def __init__(self, config: dict[str, Any], project_root: Path) -> None:
        self.enabled: bool = bool(config.get("enabled", False))
        self.engine: str = str(config.get("engine", "whisper.cpp"))
        self.language: str = str(config.get("language", "en"))
        self.threads: int = int(config.get("threads", 4))

        raw_exec = str(config.get("executable_path", "")).strip()
        self.executable_path: Path | None = (
            Path(raw_exec) if raw_exec else self._discover_whisper_binary()
        )

        raw_model = str(config.get("model_path", "")).strip()
        self.model_path: Path | None = (
            (project_root / raw_model).resolve() if raw_model else None
        )

    @staticmethod
    def _discover_whisper_binary() -> Path | None:
        for candidate in ("whisper-cli", "whisper-cli.exe", "main.exe", "whisper"):
            found = shutil.which(candidate)
            if found:
                return Path(found)
        return None

    def get_status(self) -> VoiceComponentStatus:
        if not self.enabled:
            return VoiceComponentStatus(
                name="speech_to_text",
                engine=self.engine,
                enabled=False,
                ready=False,
                detail="Disabled in config/voice.yaml",
            )

        if self.executable_path is None or not self.executable_path.exists():
            return VoiceComponentStatus(
                name="speech_to_text",
                engine=self.engine,
                enabled=True,
                ready=False,
                detail="whisper.cpp executable not found. Set executable_path in config/voice.yaml.",
            )

        if self.model_path is None or not self.model_path.exists():
            return VoiceComponentStatus(
                name="speech_to_text",
                engine=self.engine,
                enabled=True,
                ready=False,
                detail=f"Local GGML Whisper model not found at: {self.model_path}",
            )

        return VoiceComponentStatus(
            name="speech_to_text",
            engine=self.engine,
            enabled=True,
            ready=True,
            detail=f"Ready ({self.model_path.name}, threads={self.threads})",
        )

    def transcribe_wav(self, audio_path: Path) -> str:
        """Transcribe a local WAV file via whisper.cpp subprocess (when configured)."""
        status = self.get_status()
        if not status.ready or self.executable_path is None or self.model_path is None:
            raise RuntimeError(f"Whisper.cpp STT is not ready: {status.detail}")

        if not audio_path.exists():
            raise FileNotFoundError(f"Audio file not found: {audio_path}")

        command = [
            str(self.executable_path),
            "-m",
            str(self.model_path),
            "-f",
            str(audio_path),
            "-l",
            self.language,
            "-t",
            str(self.threads),
            "-nt",
        ]
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        if completed.returncode != 0:
            raise RuntimeError(f"whisper.cpp failed: {completed.stderr.strip()}")
        return completed.stdout.strip()
