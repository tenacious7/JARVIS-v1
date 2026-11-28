"""Local offline Text-to-Speech interface for Piper TTS with markdown cleaning.

Reference repository: OHF-Voice/piper1-gpl (License: GPL-3.0-or-later).
Supports both isolated CLI subprocess invocation and optional Python `piper`
API. Strips markdown syntax and skips code blocks before speaking so Jarvis
sounds natural. Never downloads voice models automatically.
"""

from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

from voice.wake_word import VoiceComponentStatus

_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_MD_BULLET_RE = re.compile(r"^\s*[-*•]\s+", re.MULTILINE)
_MD_EMPHASIS_RE = re.compile(r"(\*\*|__|\*|_|~~)")


def strip_markdown_for_speech(text: str) -> str:
    """Remove markdown syntax and omit code blocks before sending text to TTS."""
    if not text:
        return ""
    cleaned = _FENCED_CODE_RE.sub(" I have included a code snippet in the chat. ", text)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _MD_HEADING_RE.sub("", cleaned)
    cleaned = _MD_BULLET_RE.sub("", cleaned)
    cleaned = _MD_EMPHASIS_RE.sub("", cleaned)
    cleaned = re.sub(r"^\s*>\s*", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


class PiperTTS:
    """Offline neural TTS interface for locally installed Piper ONNX voices."""

    def __init__(self, config: dict[str, Any], project_root: Path) -> None:
        self.project_root = project_root
        self.enabled: bool = bool(config.get("enabled", False))
        self.engine: str = str(config.get("engine", "piper"))
        self.speaker_id: int = int(config.get("speaker_id", 0))
        self.length_scale: float = float(config.get("length_scale", 1.0))
        self.speech_speed: float = round(1.0 / max(0.5, min(2.0, self.length_scale)), 2)

        raw_model = str(config.get("voice_model_path", "")).strip()
        raw_cfg = str(config.get("voice_config_path", "")).strip()
        self.voice_model_path: Path | None = (
            (project_root / raw_model).resolve() if raw_model else None
        )
        self.voice_config_path: Path | None = (
            (project_root / raw_cfg).resolve() if raw_cfg else None
        )

    def set_speech_speed(self, speed: float) -> float:
        """Configure speech speed (0.5x = slower, 1.0x = normal, 2.0x = faster)."""
        clamped = round(max(0.5, min(2.0, float(speed))), 2)
        self.speech_speed = clamped
        # Piper length_scale is inverse of speed
        self.length_scale = round(1.0 / clamped, 3)
        return self.speech_speed

    def set_voice_model_path(self, model_path: str) -> None:
        cleaned = model_path.strip()
        if not cleaned:
            self.voice_model_path = None
            return
        candidate = Path(cleaned)
        self.voice_model_path = (
            candidate.resolve() if candidate.is_absolute() else (self.project_root / candidate).resolve()
        )

    def list_local_voices(self) -> list[str]:
        """Discover locally placed .onnx Piper voices inside data/models/piper without downloading."""
        piper_dir = self.project_root / "data" / "models" / "piper"
        if not piper_dir.exists():
            return []
        return sorted(str(p.relative_to(self.project_root)) for p in piper_dir.glob("*.onnx"))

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
            detail=f"Ready via {mode} ({self.voice_model_path.name}, speed={self.speech_speed}x)",
        )

    def synthesize_to_wav(self, text: str, output_wav: Path) -> Path:
        """Synthesize cleaned speech locally to a WAV file using installed Piper voice."""
        status = self.get_status()
        if not status.ready or self.voice_model_path is None:
            raise RuntimeError(f"Piper TTS is not ready: {status.detail}")

        speakable = strip_markdown_for_speech(text)
        if not speakable:
            raise ValueError("Nothing speakable remained after stripping markdown/code blocks.")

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
                input=speakable,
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
            voice.synthesize(speakable, wav_file)
        return output_wav
