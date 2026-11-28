"""Unified optional voice manager for Jarvis.

Coordinates AudioManager, WakeWordDetector, WhisperCppSTT, PiperTTS,
and PipecatLocalPipeline while guaranteeing text mode never fails if
voice dependencies or models are absent.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable

from voice.audio_manager import AudioDeviceStatus, AudioManager
from voice.pipecat_pipeline import PipecatLocalPipeline
from voice.speech_to_text import WhisperCppSTT
from voice.text_to_speech import PiperTTS
from voice.wake_word import VoiceComponentStatus, WakeWordDetector


class VoiceManager:
    """Manages optional local voice components independently."""

    def __init__(
        self,
        voice_config: dict[str, Any],
        project_root: Path,
        orchestrator_callback: Callable[[str], str] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self._logger = logger or logging.getLogger("jarvis.voice")
        voice_root = voice_config.get("voice", {})
        components_cfg = voice_config.get("components", {})

        self.enabled: bool = bool(voice_root.get("enabled", False))
        self.wake_phrase: str = str(voice_root.get("wake_phrase", "Hey Jarvis"))

        self.audio = AudioManager(voice_config.get("audio", {}))
        self.wake_word = WakeWordDetector(components_cfg.get("wake_word", {}), project_root)
        self.stt = WhisperCppSTT(components_cfg.get("speech_to_text", {}), project_root)
        self.tts = PiperTTS(components_cfg.get("text_to_speech", {}), project_root)
        self.pipeline = PipecatLocalPipeline(
            config=components_cfg.get("pipecat", {}),
            audio_manager=self.audio,
            wake_word=self.wake_word,
            stt=self.stt,
            tts=self.tts,
            orchestrator_callback=orchestrator_callback,
        )

    def component_statuses(self) -> list[VoiceComponentStatus]:
        return [
            self.pipeline.get_status(),
            self.wake_word.get_status(),
            self.stt.get_status(),
            self.tts.get_status(),
        ]

    def audio_status(self) -> AudioDeviceStatus:
        return self.audio.inspect_devices()

    def short_status_label(self) -> str:
        """Compact one-line status for the startup banner."""
        if not self.enabled:
            return "Not configured (optional in Phase 1)"
        statuses = self.component_statuses()
        ready_count = sum(1 for item in statuses if item.ready)
        if ready_count == len(statuses):
            return f"Ready (wake phrase: '{self.wake_phrase}')"
        return f"Partially configured ({ready_count}/{len(statuses)} components ready)"

    def detailed_report(self) -> dict[str, Any]:
        audio = self.audio_status()
        return {
            "enabled": self.enabled,
            "wake_phrase": self.wake_phrase,
            "summary": self.short_status_label(),
            "audio": {
                "sounddevice_installed": audio.dependency_installed,
                "input_device_index": audio.input_device_index,
                "output_device_index": audio.output_device_index,
                "sample_rate": audio.sample_rate,
                "error": audio.error,
            },
            "components": [
                {
                    "name": c.name,
                    "engine": c.engine,
                    "enabled": c.enabled,
                    "ready": c.ready,
                    "detail": c.detail,
                }
                for c in self.component_statuses()
            ],
            "pipeline_stages": [
                {
                    "stage": s.stage,
                    "component": s.component,
                    "local_only": s.local_only,
                    "ready": s.ready,
                }
                for s in self.pipeline.describe_topology()
            ],
        }
