"""Unified optional voice manager for Jarvis.

Coordinates:
- Continuous multi-segment voice recording sessions (Start / Pause / Resume / Finish & Send)
  with PCM VAD, deduplication, and incremental Whisper.cpp transcription
- Warm Piper TTS synthesis + sentence-level streaming TTS pipeline with instant interruption
- Optional continuous listening ("Hey Jarvis" via openWakeWord)
- Pipecat local-only pipeline topology diagnostics

Guarantees text mode never fails if voice dependencies or local models are absent.
"""

from __future__ import annotations

import logging
import tempfile
import threading
import wave
from pathlib import Path
from typing import Any, Callable

from voice.audio_manager import AudioDeviceStatus, AudioManager
from voice.pipecat_pipeline import PipecatLocalPipeline
from voice.recording_session import VoiceSessionManager
from voice.speech_to_text import WhisperCppSTT, merge_transcript_segments
from voice.streaming_tts import StreamingTTSPipeline
from voice.text_to_speech import PiperTTS, strip_markdown_for_speech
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
        self.project_root = project_root
        self._logger = logger or logging.getLogger("jarvis.voice")
        voice_root = voice_config.get("voice", {})
        components_cfg = voice_config.get("components", {})

        self.enabled: bool = bool(voice_root.get("enabled", False))
        self.continuous_listening_enabled: bool = bool(voice_root.get("continuous_listening", False))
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

        # Continuous multi-segment voice recording session manager
        self.recording_sessions = VoiceSessionManager(
            transcribe_fn=self.stt.transcribe_wav_bytes,
            merge_fn=merge_transcript_segments,
            is_stt_ready_fn=self._stt_ready_check,
        )

        # Sentence-level streaming TTS pipeline for low-latency incremental local speech
        self.streaming_tts = StreamingTTSPipeline(
            synthesize_bytes_fn=self.tts.synthesize_to_bytes,
            play_wav_bytes_fn=self._play_wav_bytes_blocking,
            stop_playback_fn=self.audio.stop_playback,
        )

        self._last_error: str | None = None

    def _stt_ready_check(self) -> tuple[bool, str]:
        st = self.stt.get_status()
        return st.ready, st.detail

    def _play_wav_bytes_blocking(self, wav_bytes: bytes, cancel_event: threading.Event) -> None:
        """Play synthesized WAV bytes synchronously while remaining immediately interruptible."""
        if cancel_event.is_set() or not wav_bytes:
            return
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp.write(wav_bytes)
                tmp_path = Path(tmp.name)

            # Calculate audio duration so sequential playback never overlaps or cuts off early
            dur_s = 0.0
            try:
                with wave.open(str(tmp_path), "rb") as wf:
                    dur_s = wf.getnframes() / float(wf.getframerate() or 16000)
            except Exception:
                dur_s = 1.0

            self.audio.play_wav_async(tmp_path)
            cancel_event.wait(min(dur_s + 0.08, 120.0))
            if cancel_event.is_set():
                self.audio.stop_playback()
        finally:
            if tmp_path and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def apply_settings(self, voice_settings: dict[str, Any]) -> None:
        """Apply persisted user voice settings safely at runtime."""
        if "enabled" in voice_settings:
            self.enabled = bool(voice_settings["enabled"])
            if not self.enabled:
                self.stop_speaking()
                self.stop_continuous_listening()
        if "input_device_index" in voice_settings or "output_device_index" in voice_settings:
            self.audio.configure_devices(
                input_device_index=voice_settings.get("input_device_index", self.audio.input_device_index),
                output_device_index=voice_settings.get("output_device_index", self.audio.output_device_index),
            )
        if "wake_word_enabled" in voice_settings:
            self.wake_word.enabled = bool(voice_settings["wake_word_enabled"])
            if not self.wake_word.enabled:
                self.stop_continuous_listening()
        if "tts_enabled" in voice_settings:
            self.tts.enabled = bool(voice_settings["tts_enabled"])
        if "stt_enabled" in voice_settings:
            self.stt.enabled = bool(voice_settings["stt_enabled"])
        if "stt_previous_model_path" in voice_settings and voice_settings["stt_previous_model_path"]:
            self.stt.set_previous_model_path(str(voice_settings["stt_previous_model_path"]))
        if "stt_model_path" in voice_settings and voice_settings["stt_model_path"]:
            self.stt.set_model_path(str(voice_settings["stt_model_path"]))
        if "tts_voice_path" in voice_settings and voice_settings["tts_voice_path"]:
            self.tts.set_voice_model_path(str(voice_settings["tts_voice_path"]))
        if "speech_speed" in voice_settings:
            self.tts.set_speech_speed(float(voice_settings["speech_speed"]))
        if "continuous_listening" in voice_settings:
            self.continuous_listening_enabled = bool(voice_settings["continuous_listening"])
            if not self.continuous_listening_enabled:
                self.stop_continuous_listening()

        # Warm up Piper asynchronously when voice + TTS are turned on and ready
        if self.enabled and self.tts.enabled and self.tts.get_status().ready and not self.tts.is_warmed_up:
            self.warmup_tts_async()

    def warmup_tts_async(self) -> None:
        """Preload local Piper engine on a daemon thread so first speech starts fast."""
        def _run() -> None:
            ok, msg = self.tts.warmup()
            if ok:
                self._logger.info("Piper TTS warmup: %s", msg)
            else:
                self._logger.debug("Piper TTS warmup skipped: %s", msg)

        threading.Thread(target=_run, name="jarvis-tts-warmup", daemon=True).start()

    def transcribe_wav_bytes(self, wav_bytes: bytes) -> tuple[bool, str]:
        """Transcribe uploaded push-to-talk WAV bytes locally using Whisper.cpp."""
        if not self.audio.validate_wav_bytes(wav_bytes):
            return False, "Invalid WAV audio data received."

        stt_status = self.stt.get_status()
        if not stt_status.ready:
            return (
                False,
                f"Local speech recognition (Whisper.cpp) is not ready: {stt_status.detail}",
            )

        try:
            transcript = self.stt.transcribe_wav_bytes(wav_bytes)
            return True, transcript
        except Exception as exc:
            self._last_error = str(exc)
            self._logger.error("STT transcription error: %s", exc)
            return False, f"Speech recognition failed: {exc}"

    def push_to_talk_local_mic(self, duration_seconds: float = 5.0) -> tuple[bool, str]:
        """Record directly from the local microphone and transcribe via Whisper.cpp."""
        if not self.enabled:
            return False, "Voice subsystem is disabled in Settings."

        self.stop_speaking()
        stt_status = self.stt.get_status()
        if not stt_status.ready:
            return False, f"Whisper.cpp is not ready: {stt_status.detail}"

        tmp_path = Path(tempfile.gettempdir()) / "jarvis_ptt_capture.wav"
        try:
            self.audio.record_to_wav(tmp_path, duration_seconds=duration_seconds)
            transcript = self.stt.transcribe_wav(tmp_path)
            return True, transcript
        except Exception as exc:
            self._last_error = str(exc)
            self._logger.error("Push-to-talk error: %s", exc)
            return False, f"Microphone capture/transcription failed: {exc}"
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def synthesize_response(self, text: str, play_locally: bool = False) -> tuple[bool, Path | None, str]:
        """Synthesize assistant text via warm Piper engine after cleaning markdown & code blocks."""
        if not self.enabled:
            return False, None, "Voice output is disabled in Settings."

        clean = strip_markdown_for_speech(text)
        if not clean:
            return False, None, "No speakable text after removing markdown and code blocks."

        tts_status = self.tts.get_status()
        if not tts_status.ready:
            return False, None, f"Local Piper TTS is not ready: {tts_status.detail}"

        out_dir = self.project_root / "data" / "tts_cache"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_wav = out_dir / "latest_response.wav"

        try:
            if play_locally:
                self.stop_speaking()
            wav_path = self.tts.synthesize_to_wav(clean, out_wav)
            if play_locally:
                self.audio.play_wav_async(wav_path)
            return True, wav_path, "Synthesized successfully via Piper."
        except Exception as exc:
            self._last_error = str(exc)
            self._logger.error("Piper TTS error: %s", exc)
            return False, None, f"TTS synthesis failed: {exc}"

    def synthesize_sentence_bytes(self, sentence: str) -> tuple[bool, bytes, str]:
        """Low-latency sentence synthesis returning raw WAV bytes without touching disk."""
        if not self.enabled:
            return False, b"", "Voice output is disabled in Settings."
        clean = strip_markdown_for_speech(sentence)
        if not clean:
            return False, b"", "Nothing speakable in sentence."
        tts_status = self.tts.get_status()
        if not tts_status.ready:
            return False, b"", f"Local Piper TTS is not ready: {tts_status.detail}"
        try:
            wav_bytes = self.tts.synthesize_to_bytes(clean)
            return True, wav_bytes, "ok"
        except Exception as exc:
            self._last_error = str(exc)
            self._logger.error("Streaming Piper sentence error: %s", exc)
            return False, b"", f"TTS synthesis failed: {exc}"

    def stop_speaking(self) -> None:
        """Immediately interrupt active local TTS playback and drain streaming TTS queues."""
        self.streaming_tts.stop()
        self.audio.stop_playback()

    def start_continuous_listening(self, on_wake: Callable[[str], None] | None = None) -> tuple[bool, str]:
        """Activate continuous wake-word listening only when explicitly enabled."""
        if not self.enabled:
            return False, "Enable Voice in Settings before activating continuous listening."
        if not self.wake_word.enabled:
            return False, "Enable Wake Word ('Hey Jarvis') in Settings first."
        callback = on_wake or (lambda phrase: self._logger.info("Wake phrase detected: %s", phrase))
        ok, msg = self.wake_word.start_listening(
            on_detected=callback,
            input_device_index=self.audio.input_device_index,
            sample_rate=self.audio.sample_rate,
        )
        if ok:
            self.continuous_listening_enabled = True
        return ok, msg

    def stop_continuous_listening(self) -> None:
        self.continuous_listening_enabled = False
        self.wake_word.stop_listening()

    def shutdown(self) -> None:
        """Cleanly stop playback, wake word, and persistent STT/TTS workers."""
        self.stop_continuous_listening()
        self.streaming_tts.shutdown()
        self.audio.stop_playback()
        self.tts.shutdown()
        self.stt.shutdown()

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
            "continuous_listening": self.continuous_listening_enabled and self.wake_word.is_listening,
            "speaking": self.audio.is_playing or self.streaming_tts.is_speaking,
            "tts_warmed_up": self.tts.is_warmed_up,
            "wake_phrase": self.wake_phrase,
            "speech_speed": self.tts.speech_speed,
            "stt_model_path": self.stt._to_display_path(self.stt.model_path),
            "stt_previous_model_path": self.stt._to_display_path(self.stt.previous_model_path),
            "available_stt_models": self.stt.list_local_models(),
            "tts_voice_path": str(self.tts.voice_model_path) if self.tts.voice_model_path else "",
            "available_local_voices": self.tts.list_local_voices(),
            "summary": self.short_status_label(),
            "last_error": self._last_error,
            "audio": {
                "sounddevice_installed": audio.dependency_installed,
                "input_device_index": audio.input_device_index,
                "output_device_index": audio.output_device_index,
                "available_inputs": audio.available_inputs,
                "available_outputs": audio.available_outputs,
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
