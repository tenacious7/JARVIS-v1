"""Local audio input/output device configuration, recording, and interruptible playback.

Lazily checks for `sounddevice` without making audio hardware mandatory
for text-mode operation. Supports Windows native `winsound` playback as a
zero-dependency fallback for WAV files.
"""

from __future__ import annotations

import importlib.util
import io
import platform
import subprocess
import threading
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class AudioDeviceStatus:
    dependency_installed: bool
    input_device_index: int | None
    output_device_index: int | None
    sample_rate: int
    channels: int
    available_inputs: list[dict[str, Any]] = field(default_factory=list)
    available_outputs: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None


class AudioManager:
    """Manages local microphone capture, speaker playback, and immediate interruption."""

    def __init__(self, audio_config: dict[str, Any]) -> None:
        self.input_device_index: int | None = audio_config.get("input_device_index")
        self.output_device_index: int | None = audio_config.get("output_device_index")
        self.sample_rate: int = int(audio_config.get("sample_rate", 16000))
        self.channels: int = int(audio_config.get("channels", 1))
        self._playback_lock = threading.Lock()
        self._is_playing = False
        self._active_proc: subprocess.Popen[bytes] | None = None

    @staticmethod
    def is_backend_available() -> bool:
        return importlib.util.find_spec("sounddevice") is not None

    @property
    def is_playing(self) -> bool:
        return self._is_playing

    def configure_devices(
        self,
        input_device_index: int | None = None,
        output_device_index: int | None = None,
    ) -> None:
        self.input_device_index = input_device_index
        self.output_device_index = output_device_index

    def inspect_devices(self) -> AudioDeviceStatus:
        """Probe audio devices safely without crashing if backend or mic is absent."""
        if not self.is_backend_available():
            return AudioDeviceStatus(
                dependency_installed=False,
                input_device_index=self.input_device_index,
                output_device_index=self.output_device_index,
                sample_rate=self.sample_rate,
                channels=self.channels,
                error="Optional package 'sounddevice' is not installed (browser microphone still works for push-to-talk).",
            )

        try:
            import sounddevice as sd  # type: ignore

            devices = sd.query_devices()
            inputs: list[dict[str, Any]] = []
            outputs: list[dict[str, Any]] = []
            for idx, dev in enumerate(devices):
                name = str(dev.get("name", f"Device {idx}"))
                if int(dev.get("max_input_channels", 0)) > 0:
                    inputs.append({"index": idx, "name": name})
                if int(dev.get("max_output_channels", 0)) > 0:
                    outputs.append({"index": idx, "name": name})

            return AudioDeviceStatus(
                dependency_installed=True,
                input_device_index=self.input_device_index,
                output_device_index=self.output_device_index,
                sample_rate=self.sample_rate,
                channels=self.channels,
                available_inputs=inputs,
                available_outputs=outputs,
            )
        except Exception as exc:
            return AudioDeviceStatus(
                dependency_installed=True,
                input_device_index=self.input_device_index,
                output_device_index=self.output_device_index,
                sample_rate=self.sample_rate,
                channels=self.channels,
                error=f"Audio device query failed: {exc}",
            )

    def record_to_wav(self, output_wav: Path, duration_seconds: float = 5.0) -> Path:
        """Record local microphone audio to a 16-bit PCM WAV file using sounddevice."""
        if not self.is_backend_available():
            raise RuntimeError(
                "Local microphone recording requires optional packages 'sounddevice' and 'numpy'."
            )
        import sounddevice as sd  # type: ignore

        frames = int(self.sample_rate * max(0.5, min(30.0, duration_seconds)))
        audio_data = sd.rec(
            frames,
            samplerate=self.sample_rate,
            channels=self.channels,
            dtype="int16",
            device=self.input_device_index,
        )
        sd.wait()

        output_wav.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(output_wav), "wb") as wf:
            wf.setnchannels(self.channels)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(audio_data.tobytes())
        return output_wav

    def play_wav_async(self, wav_path: Path) -> bool:
        """Play a local WAV file non-blockingly so it can be interrupted immediately."""
        if not wav_path.exists():
            return False

        self.stop_playback()

        def _worker() -> None:
            with self._playback_lock:
                self._is_playing = True
            try:
                if platform.system() == "Windows":
                    import winsound  # type: ignore

                    winsound.PlaySound(
                        str(wav_path),
                        winsound.SND_FILENAME | winsound.SND_ASYNC,
                    )
                    # Determine duration so _is_playing resets accurately
                    try:
                        with wave.open(str(wav_path), "rb") as wf:
                            dur = wf.getnframes() / float(wf.getframerate() or 16000)
                        end_event = threading.Event()
                        end_event.wait(min(dur + 0.15, 120.0))
                    except Exception:
                        pass
                elif self.is_backend_available():
                    import sounddevice as sd  # type: ignore
                    import numpy as np  # type: ignore

                    with wave.open(str(wav_path), "rb") as wf:
                        sr = wf.getframerate()
                        raw = wf.readframes(wf.getnframes())
                        ch = wf.getnchannels()
                    samples = np.frombuffer(raw, dtype=np.int16)
                    if ch > 1:
                        samples = samples.reshape(-1, ch)
                    sd.play(samples, samplerate=sr, device=self.output_device_index)
                    sd.wait()
            except Exception:
                pass
            finally:
                with self._playback_lock:
                    self._is_playing = False

        thread = threading.Thread(target=_worker, name="jarvis-audio-play", daemon=True)
        thread.start()
        return True

    def stop_playback(self) -> None:
        """Immediately halt any active local audio playback (voice interruption)."""
        with self._playback_lock:
            self._is_playing = False
            if platform.system() == "Windows":
                try:
                    import winsound  # type: ignore

                    winsound.PlaySound(None, winsound.SND_PURGE)
                except Exception:
                    pass
            if self.is_backend_available():
                try:
                    import sounddevice as sd  # type: ignore

                    sd.stop()
                except Exception:
                    pass
            if self._active_proc is not None:
                try:
                    self._active_proc.terminate()
                except Exception:
                    pass
                self._active_proc = None

    @staticmethod
    def validate_wav_bytes(data: bytes) -> bool:
        """Verify uploaded bytes form a valid WAV container."""
        if not data or len(data) < 44:
            return False
        try:
            with wave.open(io.BytesIO(data), "rb") as wf:
                return wf.getnchannels() >= 1 and wf.getframerate() >= 8000
        except Exception:
            return False
