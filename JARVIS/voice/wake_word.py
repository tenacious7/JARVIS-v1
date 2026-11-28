"""Local wake-word detection interface using openWakeWord ("Hey Jarvis").

Never downloads model weights automatically and never keeps the microphone
active unless continuous listening is explicitly enabled and ready.
"""

from __future__ import annotations

import importlib.util
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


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
        self._stop_event = threading.Event()
        self._listener_thread: threading.Thread | None = None
        self._listening: bool = False

    @property
    def is_listening(self) -> bool:
        return self._listening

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

        state = "Listening" if self._listening else "Ready"
        return VoiceComponentStatus(
            name="wake_word",
            engine=self.engine,
            enabled=True,
            ready=True,
            detail=f"{state} for '{self.phrase}' ({self.model_path.name})",
        )

    def start_listening(
        self,
        on_detected: Callable[[str], None],
        input_device_index: int | None = None,
        sample_rate: int = 16000,
    ) -> tuple[bool, str]:
        """Start optional continuous wake-word listening only if explicitly enabled & ready."""
        status = self.get_status()
        if not status.ready or self.model_path is None:
            return False, f"Cannot start continuous listening: {status.detail}"

        if importlib.util.find_spec("sounddevice") is None or importlib.util.find_spec("numpy") is None:
            return False, "Continuous listening requires optional packages 'sounddevice' and 'numpy'."

        if self._listening:
            return True, f"Already listening for '{self.phrase}'."

        self._stop_event.clear()

        def _loop() -> None:
            self._listening = True
            try:
                import numpy as np  # type: ignore
                import sounddevice as sd  # type: ignore
                from openwakeword.model import Model as OWWModel  # type: ignore

                oww = OWWModel(wakeword_models=[str(self.model_path)])
                chunk_samples = 1280  # 80ms frames at 16kHz

                with sd.InputStream(
                    samplerate=sample_rate,
                    channels=1,
                    dtype="int16",
                    blocksize=chunk_samples,
                    device=input_device_index,
                ) as stream:
                    while not self._stop_event.is_set():
                        data, _overflowed = stream.read(chunk_samples)
                        pcm = np.squeeze(data)
                        prediction = oww.predict(pcm)
                        for score in prediction.values():
                            if float(score) >= self.threshold:
                                on_detected(self.phrase)
                                break
            except Exception:
                pass
            finally:
                self._listening = False

        self._listener_thread = threading.Thread(
            target=_loop,
            name="jarvis-wake-word",
            daemon=True,
        )
        self._listener_thread.start()
        return True, f"Continuous listening started for '{self.phrase}'."

    def stop_listening(self) -> None:
        """Stop continuous microphone listening and release audio input immediately."""
        self._stop_event.set()
        if self._listener_thread and self._listener_thread.is_alive():
            self._listener_thread.join(timeout=1.5)
        self._listening = False
