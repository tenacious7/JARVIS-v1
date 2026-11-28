"""Local offline Text-to-Speech interface for Piper TTS.

Reference repository: OHF-Voice/piper1-gpl (License: GPL-3.0-or-later).
Supports both optional Python `piper` package and subprocess `piper` CLI
so users maintain clean licensing boundaries and zero cloud TTS dependency.
Never downloads voice models automatically.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

from voice.wake_word import VoiceComponentStatus


class PiperTTS:
    """Offline neural TTS interface for locally installed Piper ONNX voices."""

    def __init__(self, config: dict[str, Any], project_root: Path) -> None:
        self.enabled: bool = bool(config.get("enabled", False))
        self.engine: str = str(config.get("engine", "piper"))
        self.speaker_id: int = int(config.get("speaker_id", 0))
        self.length_scale: float = float(config.get("length_scale", 1.0))

        raw_model = str(config.get("voice_model_path", "")).strip()
        raw_cfg = str(config.get("voice_config_path", "")).strip()
        self.voice_model_path: Path | None = (
            (project_root / raw_model).resolve() if raw_model else None
        )
        self.voice_config_path: Path | None = (
            (project_root / raw_cfg).resolve() if raw_cfg else None
        )

    @staticmethod
    def is_python_package_installed() -> bool:
        return importlib.util.find_spec("piper") is not None

    @staticmethod
    def find_cli_binary() -> Path | None:
        for candidate in ("piper", "piper.exe"):
            found = shutil.which(candidate)
            if found:
                return Path(found)
        return None

    def get_status(self) -> VoiceComponentStatus:
        if not self.enabled:
            return VoiceComponentStatus(
                name="text_to_speech",
                engine=self.engine,
                enabled=False,
                ready=False,
                detail="Disabled in config/voice.yaml (GPL-3.0-or-later optional backend)",
            )

        has_pkg = self.is_python_package_installed()
        cli_bin = self.find_cli_binary()
        if not has_pkg and cli_bin is None:
            return VoiceComponentStatus(
                name="text_to_speech",
                engine=self.engine,
                enabled=True,
                ready=False,
                detail="Neither 'piper-tts' Python package nor 'piper' CLI was found.",
            )

        if self.voice_model_path is None or not self.voice_model_path.exists():
            return VoiceComponentStatus(
                name="text_to_speech",
                engine=self.engine,
                enabled=True,
                ready=False,
                detail=f"Local Piper ONNX voice missing at: {self.voice_model_path}",
            )

        mode = "CLI subprocess" if cli_bin is not None else "Python API"
        return VoiceComponentStatus(
            name="text_to_speech",
            engine=self.engine,
            enabled=True,
            ready=True,
            detail=f"Ready via {mode} ({self.voice_model_path.name})",
        )

    def synthesize_to_wav(self, text: str, output_wav: Path) -> Path:
        """Synthesize text locally to a WAV file using installed Piper voice."""
        status = self.get_status()
        if not status.ready or self.voice_model_path is None:
            raise RuntimeError(f"Piper TTS is not ready: {status.detail}")

        output_wav.parent.mkdir(parents=True, exist_ok=True)
        cli_bin = self.find_cli_binary()

        # Prefer isolated CLI invocation when available (clean GPL-3.0 process boundary)
        if cli_bin is not None:
            cmd = [
                str(cli_bin),
                "--model",
                str(self.voice_model_path),
                "--output_file",
                str(output_wav),
                "--length_scale",
                str(self.length_scale),
            ]
            completed = subprocess.run(
                cmd,
                input=text,
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
            )
            if completed.returncode != 0:
                raise RuntimeError(f"Piper CLI failed: {completed.stderr.strip()}")
            return output_wav

        from piper import PiperVoice  # type: ignore

        voice = PiperVoice.load(str(self.voice_model_path))
        with wave.open(str(output_wav), "wb") as wav_file:
            voice.synthesize(text, wav_file)
        return output_wav
