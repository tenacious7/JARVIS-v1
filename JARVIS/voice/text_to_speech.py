"""Local offline Text-to-Speech interface for Piper TTS with model reuse and warmup.

Reference repository: OHF-Voice/piper1-gpl (License: GPL-3.0-or-later).
Optimizations for low-latency incremental speech:
- Reuses a persistent Piper CLI worker (`--json-input`) OR a cached Python `PiperVoice`
  instance so the ONNX model is NOT reloaded from disk on every sentence.
- Supports `warmup()` so the first spoken sentence has minimal startup latency.
- Strips markdown syntax and skips code blocks before speaking so Jarvis sounds natural.
- Never downloads voice models automatically.
"""

from __future__ import annotations

import importlib.util
import io
import json
import logging
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import Any

from voice.wake_word import VoiceComponentStatus

_TOOL_CALL_BLOCK_RE = re.compile(r"<tool_call\b[\s\S]*?(?:</tool_call>|$)", re.I)
_FENCED_CODE_RE = re.compile(r"```([a-zA-Z0-9_+-]*)[\s\S]*?```", re.MULTILINE)
_UNCLOSED_FENCE_RE = re.compile(r"```[a-zA-Z0-9_+-]*[\s\S]*$", re.MULTILINE)
_JSON_OBJECT_RE = re.compile(r"\{[\s\S]*?\"[\w-]+\"\s*:[\s\S]*?\}")
_URL_OR_URI_RE = re.compile(r"(?:https?://\S+|spotify:\S+)", re.I)
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_MD_BULLET_RE = re.compile(r"^\s*[-*•]\s+", re.MULTILINE)
_MD_EMPHASIS_RE = re.compile(r"(\*\*|__|\*|_|~~)")
_SPOKEN_META_NOTES_RE = re.compile(
    r"\s*\((?:verified playing|Remembered permission[^)]*|Local Windows fallback[^)]*|live local telemetry|live nvidia-smi telemetry|retrieved online[^)]*)\)",
    re.I,
)
_BARE_CODE_LANG_RE = re.compile(
    r"^\s*(?:json|yaml|yml|bash|sh|powershell|python|py|javascript|js|typescript|ts|html|css|xml|sql)\s*$",
    re.I,
)


def _replace_fenced_block(match: re.Match[str]) -> str:
    lang = (match.group(1) or "").strip().lower()
    body = match.group(0)
    # Never announce JSON / tool payloads or raw structured data in speech
    if lang in ("json", "yaml", "yml", "xml", "toml") or '"tool"' in body or '"arguments"' in body:
        return " "
    return " I have included a code snippet in the chat. "


def strip_markdown_for_speech(text: str) -> str:
    """Remove markdown, code fences, JSON/tool payloads, and URLs before sending text to TTS."""
    if not text:
        return ""
    cleaned = _TOOL_CALL_BLOCK_RE.sub(" ", text)
    cleaned = _FENCED_CODE_RE.sub(_replace_fenced_block, cleaned)
    cleaned = _UNCLOSED_FENCE_RE.sub(" ", cleaned)
    cleaned = _JSON_OBJECT_RE.sub(" ", cleaned)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _URL_OR_URI_RE.sub(" ", cleaned)
    cleaned = _SPOKEN_META_NOTES_RE.sub("", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = cleaned.replace("`", "")
    cleaned = _MD_HEADING_RE.sub("", cleaned)
    cleaned = _MD_BULLET_RE.sub("", cleaned)
    cleaned = _MD_EMPHASIS_RE.sub("", cleaned)
    cleaned = re.sub(r"^\s*>\s*", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if _BARE_CODE_LANG_RE.match(cleaned):
        return ""
    return cleaned


class PiperTTS:
    """Offline neural TTS interface for locally installed Piper ONNX voices with warm engine reuse."""

    def __init__(self, config: dict[str, Any], project_root: Path) -> None:
        self.project_root = project_root
        self._logger = logging.getLogger("jarvis.voice.tts")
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

        # Warm reusable engine state (protected by _engine_lock)
        self._engine_lock = threading.Lock()
        self._cached_voice: Any = None
        self._cached_voice_path: Path | None = None
        self._cli_worker: subprocess.Popen[str] | None = None
        self._cli_worker_key: tuple[str, float, int] | None = None
        self._cli_json_mode_supported: bool = True
        self._warmed_up: bool = False

    def set_speech_speed(self, speed: float) -> float:
        """Configure speech speed (0.5x = slower, 1.0x = normal, 2.0x = faster)."""
        clamped = round(max(0.5, min(2.0, float(speed))), 2)
        self.speech_speed = clamped
        self.length_scale = round(1.0 / clamped, 3)
        self._stop_cli_worker()
        return self.speech_speed

    def set_voice_model_path(self, model_path: str) -> None:
        cleaned = model_path.strip()
        with self._engine_lock:
            self._cached_voice = None
            self._cached_voice_path = None
            self._warmed_up = False
        self._stop_cli_worker()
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

    @property
    def is_warmed_up(self) -> bool:
        return self._warmed_up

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

        mode = "persistent CLI worker" if cli_bin is not None else "cached Python API"
        warm = ", warm" if self._warmed_up else ""
        return VoiceComponentStatus(
            name="text_to_speech",
            engine=self.engine,
            enabled=True,
            ready=True,
            detail=f"Ready via {mode} ({self.voice_model_path.name}, speed={self.speech_speed}x{warm})",
        )

    def warmup(self) -> tuple[bool, str]:
        """Preload the local Piper voice model so the first spoken sentence has minimal latency."""
        status = self.get_status()
        if not status.ready or self.voice_model_path is None:
            return False, status.detail

        with self._engine_lock:
            cli_bin = self.find_cli_binary()
            if cli_bin is not None:
                if self._ensure_cli_worker_locked(cli_bin):
                    self._warmed_up = True
                    return True, "Piper persistent CLI worker warmed up."
                return True, "Piper CLI ready (per-sentence mode)."

            try:
                self._get_or_load_python_voice_locked()
                self._warmed_up = True
                return True, "Piper Python ONNX voice loaded and warm."
            except Exception as exc:
                return False, f"Piper warmup failed: {exc}"

    def _get_or_load_python_voice_locked(self) -> Any:
        assert self.voice_model_path is not None
        if self._cached_voice is not None and self._cached_voice_path == self.voice_model_path:
            return self._cached_voice
        from piper import PiperVoice  # type: ignore

        cfg = str(self.voice_config_path) if (self.voice_config_path and self.voice_config_path.exists()) else None
        self._cached_voice = (
            PiperVoice.load(str(self.voice_model_path), config_path=cfg)
            if cfg
            else PiperVoice.load(str(self.voice_model_path))
        )
        self._cached_voice_path = self.voice_model_path
        return self._cached_voice

    def _ensure_cli_worker_locked(self, cli_bin: Path) -> bool:
        """Start or reuse a persistent `piper --json-input` worker process."""
        if not self._cli_json_mode_supported or self.voice_model_path is None:
            return False

        key = (str(self.voice_model_path), self.length_scale, self.speaker_id)
        if (
            self._cli_worker is not None
            and self._cli_worker.poll() is None
            and self._cli_worker_key == key
        ):
            return True

        self._stop_cli_worker_locked()
        cmd = [
            str(cli_bin),
            "--model",
            str(self.voice_model_path),
            "--json-input",
            "--length_scale",
            str(self.length_scale),
        ]
        if self.voice_config_path and self.voice_config_path.exists():
            cmd.extend(["--config", str(self.voice_config_path)])

        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                shell=False,
            )
            # Brief check that worker didn't immediately reject --json-input
            time.sleep(0.05)
            if proc.poll() is not None:
                self._cli_json_mode_supported = False
                return False
            self._cli_worker = proc
            self._cli_worker_key = key
            return True
        except Exception:
            self._cli_json_mode_supported = False
            return False

    def _synthesize_via_cli_worker_locked(self, cli_bin: Path, speakable: str, output_wav: Path) -> bool:
        if not self._ensure_cli_worker_locked(cli_bin):
            return False
        proc = self._cli_worker
        if proc is None or proc.stdin is None or proc.stdout is None:
            return False
        try:
            payload = json.dumps(
                {
                    "text": speakable,
                    "output_file": str(output_wav),
                    "speaker_id": self.speaker_id,
                    "length_scale": self.length_scale,
                },
                ensure_ascii=False,
            )
            proc.stdin.write(payload + "\n")
            proc.stdin.flush()

            # Piper --json-input prints the output_file path on stdout once WAV is flushed
            out_line = proc.stdout.readline()
            if not out_line and proc.poll() is not None:
                self._stop_cli_worker_locked()
                self._cli_json_mode_supported = False
                return False
            return output_wav.exists() and output_wav.stat().st_size >= 44
        except Exception:
            self._stop_cli_worker_locked()
            self._cli_json_mode_supported = False
            return False

    def synthesize_to_wav(self, text: str, output_wav: Path) -> Path:
        """Synthesize cleaned speech locally to a WAV file using warm Piper voice."""
        status = self.get_status()
        if not status.ready or self.voice_model_path is None:
            raise RuntimeError(f"Piper TTS is not ready: {status.detail}")

        speakable = strip_markdown_for_speech(text)
        if not speakable:
            raise ValueError("Nothing speakable remained after stripping markdown/code blocks.")

        output_wav.parent.mkdir(parents=True, exist_ok=True)
        cli_bin = self.find_cli_binary()

        with self._engine_lock:
            # 1. Prefer persistent Piper CLI worker (keeps ONNX voice warm across sentences)
            if cli_bin is not None:
                if self._synthesize_via_cli_worker_locked(cli_bin, speakable, output_wav):
                    self._warmed_up = True
                    return output_wav

                # Clean fallback to single-shot CLI if binary doesn't support --json-input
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
                    shell=False,
                )
                if completed.returncode != 0:
                    raise RuntimeError(f"Piper CLI failed: {completed.stderr.strip()}")
                self._warmed_up = True
                return output_wav

            # 2. Cached Python `piper-tts` voice (loaded once, reused for all subsequent sentences)
            voice = self._get_or_load_python_voice_locked()
            with wave.open(str(output_wav), "wb") as wav_file:
                try:
                    voice.synthesize(speakable, wav_file, length_scale=self.length_scale)
                except TypeError:
                    voice.synthesize(speakable, wav_file)
            self._warmed_up = True
            return output_wav

    def synthesize_to_bytes(self, text: str) -> bytes:
        """Synthesize cleaned speech directly to WAV bytes (ideal for streaming queues & HTTP)."""
        status = self.get_status()
        if not status.ready or self.voice_model_path is None:
            raise RuntimeError(f"Piper TTS is not ready: {status.detail}")

        speakable = strip_markdown_for_speech(text)
        if not speakable:
            raise ValueError("Nothing speakable remained after stripping markdown/code blocks.")

        # Fast in-memory path when using cached Python PiperVoice (zero disk I/O!)
        cli_bin = self.find_cli_binary()
        if cli_bin is None:
            with self._engine_lock:
                voice = self._get_or_load_python_voice_locked()
                buf = io.BytesIO()
                with wave.open(buf, "wb") as wav_file:
                    try:
                        voice.synthesize(speakable, wav_file, length_scale=self.length_scale)
                    except TypeError:
                        voice.synthesize(speakable, wav_file)
                self._warmed_up = True
                return buf.getvalue()

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp_path = Path(tmp.name)
            self.synthesize_to_wav(speakable, tmp_path)
            return tmp_path.read_bytes()
        finally:
            if tmp_path and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def _stop_cli_worker_locked(self) -> None:
        if self._cli_worker is not None:
            try:
                if self._cli_worker.stdin:
                    self._cli_worker.stdin.close()
                self._cli_worker.terminate()
                self._cli_worker.wait(timeout=1.5)
            except Exception:
                try:
                    self._cli_worker.kill()
                except Exception:
                    pass
            self._cli_worker = None
            self._cli_worker_key = None

    def _stop_cli_worker(self) -> None:
        with self._engine_lock:
            self._stop_cli_worker_locked()

    def shutdown(self) -> None:
        """Cleanly terminate persistent Piper worker and release cached references."""
        with self._engine_lock:
            self._stop_cli_worker_locked()
            self._cached_voice = None
            self._cached_voice_path = None
            self._warmed_up = False
