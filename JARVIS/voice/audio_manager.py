"""Local audio input/output device configuration and safe discovery.

Lazily checks for `sounddevice` without making audio hardware mandatory
for Phase 1 text-mode operation.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class AudioDeviceStatus:
    dependency_installed: bool
    input_device_index: int | None
    output_device_index: int | None
    sample_rate: int
    channels: int
    available_inputs: list[str] = field(default_factory=list)
    available_outputs: list[str] = field(default_factory=list)
    error: str | None = None


class AudioManager:
    """Manages local microphone and speaker configuration gracefully."""

    def __init__(self, audio_config: dict[str, Any]) -> None:
        self.input_device_index: int | None = audio_config.get("input_device_index")
        self.output_device_index: int | None = audio_config.get("output_device_index")
        self.sample_rate: int = int(audio_config.get("sample_rate", 16000))
        self.channels: int = int(audio_config.get("channels", 1))

    @staticmethod
    def is_backend_available() -> bool:
        return importlib.util.find_spec("sounddevice") is not None

    def inspect_devices(self) -> AudioDeviceStatus:
        """Probe audio devices safely without crashing if backend or mic is absent."""
        if not self.is_backend_available():
            return AudioDeviceStatus(
                dependency_installed=False,
                input_device_index=self.input_device_index,
                output_device_index=self.output_device_index,
                sample_rate=self.sample_rate,
                channels=self.channels,
                error="Optional package 'sounddevice' is not installed.",
            )

        try:
            import sounddevice as sd  # type: ignore

            devices = sd.query_devices()
            inputs: list[str] = []
            outputs: list[str] = []
            for idx, dev in enumerate(devices):
                name = str(dev.get("name", f"Device {idx}"))
                if int(dev.get("max_input_channels", 0)) > 0:
                    inputs.append(f"[{idx}] {name}")
                if int(dev.get("max_output_channels", 0)) > 0:
                    outputs.append(f"[{idx}] {name}")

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
