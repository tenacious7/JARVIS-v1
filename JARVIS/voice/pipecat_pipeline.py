"""Modular local Pipecat voice pipeline adapter.

Reference repository: pipecat-ai/pipecat (License: BSD-2-Clause).
Prepares the local-only streaming frame pipeline topology:
    LocalAudioInput -> WakeWord -> WhisperCppSTT -> JarvisOrchestrator -> PiperTTS -> LocalAudioOutput

Explicitly rejects cloud transports (Daily, LiveKit Cloud, Twilio) and cloud AI providers.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from typing import Any, Callable

from voice.audio_manager import AudioManager
from voice.speech_to_text import WhisperCppSTT
from voice.text_to_speech import PiperTTS
from voice.wake_word import VoiceComponentStatus, WakeWordDetector


@dataclass(frozen=True)
class PipelineStageSpec:
    stage: str
    component: str
    local_only: bool
    ready: bool


class PipecatLocalPipeline:
    """Prepares and validates a local-only Pipecat voice pipeline."""

    def __init__(
        self,
        config: dict[str, Any],
        audio_manager: AudioManager,
        wake_word: WakeWordDetector,
        stt: WhisperCppSTT,
        tts: PiperTTS,
        orchestrator_callback: Callable[[str], str] | None = None,
    ) -> None:
        self.enabled: bool = bool(config.get("enabled", False))
        self.transport: str = str(config.get("transport", "local_audio"))
        self.allow_interruptions: bool = bool(config.get("allow_interruptions", True))
        self._audio = audio_manager
        self._wake_word = wake_word
        self._stt = stt
        self._tts = tts
        self._orchestrator_callback = orchestrator_callback

    @staticmethod
    def is_pipecat_installed() -> bool:
        return importlib.util.find_spec("pipecat") is not None

    def get_status(self) -> VoiceComponentStatus:
        if not self.enabled:
            return VoiceComponentStatus(
                name="pipecat_pipeline",
                engine="pipecat",
                enabled=False,
                ready=False,
                detail="Disabled in config/voice.yaml (text mode active)",
            )

        if self.transport != "local_audio":
            return VoiceComponentStatus(
                name="pipecat_pipeline",
                engine="pipecat",
                enabled=True,
                ready=False,
                detail=f"Unsupported transport '{self.transport}'. Only 'local_audio' is permitted.",
            )

        if not self.is_pipecat_installed():
            return VoiceComponentStatus(
                name="pipecat_pipeline",
                engine="pipecat",
                enabled=True,
                ready=False,
                detail="Optional package 'pipecat-ai' is not installed.",
            )

        stt_status = self._stt.get_status()
        tts_status = self._tts.get_status()
        if not stt_status.ready or not tts_status.ready:
            return VoiceComponentStatus(
                name="pipecat_pipeline",
                engine="pipecat",
                enabled=True,
                ready=False,
                detail="Pipecat installed, waiting for local Whisper.cpp STT and Piper TTS setup.",
            )

        return VoiceComponentStatus(
            name="pipecat_pipeline",
            engine="pipecat",
            enabled=True,
            ready=True,
            detail=f"Ready (transport={self.transport}, interruptions={self.allow_interruptions})",
        )

    def describe_topology(self) -> list[PipelineStageSpec]:
        """Return the ordered local-only pipeline stages for diagnostics."""
        audio_ok = self._audio.is_backend_available()
        return [
            PipelineStageSpec("input", "AudioManager (microphone)", True, audio_ok),
            PipelineStageSpec("wake_word", self._wake_word.engine, True, self._wake_word.get_status().ready),
            PipelineStageSpec("stt", self._stt.engine, True, self._stt.get_status().ready),
            PipelineStageSpec(
                "orchestrator",
                "JarvisOrchestrator (Ollama)",
                True,
                self._orchestrator_callback is not None,
            ),
            PipelineStageSpec("tts", self._tts.engine, True, self._tts.get_status().ready),
            PipelineStageSpec("output", "AudioManager (speaker)", True, audio_ok),
        ]


class RealtimeVoiceTurnState:
    """Pipecat-inspired local full-duplex turn-taking state tracker with barge-in support.

    States: idle -> listening -> user_speaking -> transcribing -> thinking -> speaking -> listening
    """

    VALID_STATES = frozenset(
        {"idle", "listening", "user_speaking", "transcribing", "thinking", "speaking"}
    )

    def __init__(self, allow_interruptions: bool = True) -> None:
        self.allow_interruptions = bool(allow_interruptions)
        self.state: str = "idle"
        self.interruption_count: int = 0

    def transition(self, new_state: str) -> str:
        if new_state not in self.VALID_STATES:
            raise ValueError(f"Invalid voice turn state: {new_state}")
        self.state = new_state
        return self.state

    def handle_user_speech_detected(self) -> bool:
        """Return True if an active assistant speaking/thinking turn should be interrupted (barge-in)."""
        if self.state in ("speaking", "thinking") and self.allow_interruptions:
            self.interruption_count += 1
            self.state = "user_speaking"
            return True
        if self.state == "listening":
            self.state = "user_speaking"
        return False

