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
_JSON_ARRAY_OBJ_RE = re.compile(r"\[\s*\{[\s\S]*?\}\s*\]")
_JSON_KV_FRAGMENT_RE = re.compile(
    r'(?:^|\s)"(?:tool|arguments|action|query|url|uri|output_file|speaker_id|length_scale|status|error|ok|result|detail)"\s*:\s*[^\n,;]+',
    re.I,
)
_XML_TAG_RE = re.compile(r"</?[a-zA-Z_][a-zA-Z0-9_:-]*(?:\s+[^>]*)?>")
_URL_OR_URI_RE = re.compile(r"(?:https?://\S+|spotify:\S+|www\.\S+)", re.I)
_WIN_PATH_RE = re.compile(r"\b[A-Za-z]:\\(?:[^\s,;\"'()]+)")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$", re.MULTILINE)
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_MD_BULLET_RE = re.compile(r"^\s*(?:[-*•]+|\d+[.)])\s+", re.MULTILINE)
_MD_EMPHASIS_RE = re.compile(r"(\*\*|__|\*|_|~~)")
_DECORATIVE_RUN_RE = re.compile(r"[-=_*~#]{3,}")
_SPOKEN_META_NOTES_RE = re.compile(
    r"\s*\((?:verified playing|Remembered permission[^)]*|Local Windows fallback[^)]*|live local telemetry|live nvidia-smi telemetry|retrieved online[^)]*)\)",
    re.I,
)
_BARE_CODE_LANG_RE = re.compile(
    r"^\s*(?:(?:json|yaml|yml|bash|sh|powershell|python|py|javascript|js|typescript|ts|html|css|xml|sql|code)\b[\s,.:;]*)+$",
    re.I,
)
_REPEATED_JSON_WORD_RE = re.compile(r"\bjson(?:\s*[,.:;/\-]?\s*json)+\b", re.I)
# Strip emojis & dingbats that cause Piper ONNX voices to emit static/noise glitches
_NON_SPEECH_SYMBOLS_RE = re.compile(
    r"[\U00010000-\U0010FFFF\u2600-\u27BF\u2300-\u23FF\u2500-\u25FF\u2B00-\u2BFF]+"
)
_NOISY_BRACKETS_RE = re.compile(r"[{}\[\]\\|^~<>]+")


def _replace_fenced_block(match: re.Match[str]) -> str:
    lang = (match.group(1) or "").strip().lower()
    body = match.group(0)
    # Never announce JSON / tool payloads or raw structured data in speech
    if lang in ("json", "yaml", "yml", "xml", "toml") or '"tool"' in body or '"arguments"' in body:
        return " "
    return " I have included a code snippet in the chat. "


def strip_markdown_for_speech(text: str) -> str:
    """Sanitize text into clean, natural human speech before sending to Piper TTS.

    Eliminates JSON/tool payloads, code blocks, URLs, markdown syntax, emojis,
    and punctuation noise so Piper sounds smooth and natural.
    """
    if not text:
        return ""
    cleaned = _TOOL_CALL_BLOCK_RE.sub(" ", text)
    cleaned = _FENCED_CODE_RE.sub(_replace_fenced_block, cleaned)
    cleaned = _UNCLOSED_FENCE_RE.sub(" ", cleaned)
    cleaned = _JSON_ARRAY_OBJ_RE.sub(" ", cleaned)
    cleaned = _JSON_OBJECT_RE.sub(" ", cleaned)
    cleaned = _JSON_KV_FRAGMENT_RE.sub(" ", cleaned)
    cleaned = _XML_TAG_RE.sub(" ", cleaned)
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _URL_OR_URI_RE.sub(" ", cleaned)
    cleaned = _WIN_PATH_RE.sub(" ", cleaned)
    cleaned = _SPOKEN_META_NOTES_RE.sub("", cleaned)
    cleaned = _MD_TABLE_SEP_RE.sub(" ", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = cleaned.replace("`", "")
    cleaned = _MD_HEADING_RE.sub("", cleaned)
    cleaned = _MD_BULLET_RE.sub("", cleaned)
    cleaned = _MD_EMPHASIS_RE.sub("", cleaned)
    cleaned = _DECORATIVE_RUN_RE.sub(" ", cleaned)
    cleaned = _NON_SPEECH_SYMBOLS_RE.sub(" ", cleaned)
    cleaned = _NOISY_BRACKETS_RE.sub(" ", cleaned)
    cleaned = _REPEATED_JSON_WORD_RE.sub(" ", cleaned)
    cleaned = re.sub(r"^\s*>\s*", "", cleaned, flags=re.MULTILINE)
    # Convert line breaks into gentle pauses so list items don't run together
    cleaned = re.sub(r"\s*\n+\s*", ". ", cleaned)
    cleaned = re.sub(r"\.{2,}", ".", cleaned)
    cleaned = re.sub(r"([.!?])\s*\.", r"\1", cleaned)
    cleaned = re.sub(r"\s+([.,!?;:])", r"\1", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).lstrip(" \t\r\n.,;:-").rstrip(" \t\r\n,;:-")
    if not cleaned or not re.search(r"[A-Za-z0-9]", cleaned):
        return ""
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
        self._warmed_up: bool = False

    def set_speech_speed(self, speed: float) -> float:
        """Configure speech speed (0.5x = slower, 1.0x = normal, 2.0x = faster)."""
        clamped = round(max(0.5, min(2.0, float(speed))), 2)
        self.speech_speed = clamped
        self.length_scale = round(1.0 / clamped, 3)
        return self.speech_speed

    def set_voice_model_path(self, model_path: str) -> None:
        cleaned = model_path.strip()
        with self._engine_lock:
            self._cached_voice = None
            self._cached_voice_path = None
            self._warmed_up = False
        if not cleaned:
            self.voice_model_path = None
            return
        candidate = Path(cleaned)
        self.voice_model_path = (
            candidate.resolve() if candidate.is_absolute() else (self.project_root / candidate).resolve()
        )
        # Auto-pair matching .onnx.json sidecar config if present
        sidecar = Path(f"{self.voice_model_path}.json")
        if sidecar.exists():
            self.voice_config_path = sidecar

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

        mode = "cached Python API" if has_pkg else "plain-text CLI"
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
            if self.is_python_package_installed():
                try:
                    self._get_or_load_python_voice_locked()
                    self._warmed_up = True
                    return True, "Piper Python ONNX voice loaded and warm."
                except Exception as exc:
                    return False, f"Piper warmup failed: {exc}"
            if self.find_cli_binary() is not None:
                self._warmed_up = True
                return True, "Piper plain-text CLI ready."
            return False, "No Piper backend available."

    def _get_or_load_python_voice_locked(self) -> Any:
        assert self.voice_model_path is not None
        if self._cached_voice is not None and self._cached_voice_path == self.voice_model_path:
            return self._cached_voice
        from piper import PiperVoice  # type: ignore

        sidecar = Path(f"{self.voice_model_path}.json")
        cfg_path = sidecar if sidecar.exists() else (
            self.voice_config_path if (self.voice_config_path and self.voice_config_path.exists()) else None
        )
        self._cached_voice = (
            PiperVoice.load(str(self.voice_model_path), config_path=str(cfg_path))
            if cfg_path
            else PiperVoice.load(str(self.voice_model_path))
        )
        self._cached_voice_path = self.voice_model_path
        return self._cached_voice

    def _synthesize_with_python_voice_locked(self, speakable: str, wav_file: wave.Wave_write) -> None:
        """Synthesize cleanly via both OHF-Voice/piper1-gpl (>=1.3) and legacy piper-tts APIs."""
        voice = self._get_or_load_python_voice_locked()

        # 1. Modern OHF-Voice/piper1-gpl API: voice.synthesize_wav(text, wav_file, syn_config=SynthesisConfig(...))
        if hasattr(voice, "synthesize_wav"):
            syn_config = None
            try:
                from piper import SynthesisConfig  # type: ignore

                syn_config = SynthesisConfig(
                    length_scale=self.length_scale,
                    noise_scale=0.667,
                    noise_w_scale=0.8,
                )
            except Exception:
                syn_config = None
            if syn_config is not None:
                try:
                    voice.synthesize_wav(speakable, wav_file, syn_config=syn_config)
                    return
                except TypeError:
                    pass
            voice.synthesize_wav(speakable, wav_file)
            return

        # 2. Legacy rhasspy/piper Python API: voice.synthesize(text, wav_file, length_scale=...)
        try:
            res = voice.synthesize(speakable, wav_file, length_scale=self.length_scale)
        except TypeError:
            res = voice.synthesize(speakable, wav_file)

        # Handle generator-based AudioChunk return if a custom build exposes synthesize() only
        if res is not None and hasattr(res, "__iter__"):
            sample_rate = getattr(getattr(voice, "config", None), "sample_rate", 22050)
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(int(sample_rate))
            for chunk in res:
                raw_bytes = getattr(chunk, "audio_int16_bytes", None)
                if raw_bytes:
                    wav_file.writeframes(raw_bytes)
                elif isinstance(chunk, (bytes, bytearray)):
                    wav_file.writeframes(bytes(chunk))

    def _synthesize_via_plain_cli_locked(self, cli_bin: Path, speakable: str, output_wav: Path) -> None:
        """Invoke Piper CLI strictly with clean plain-text stdin (never JSON stdin)."""
        sidecar = Path(f"{self.voice_model_path}.json") if self.voice_model_path else None
        cfg = sidecar if (sidecar and sidecar.exists()) else (
            self.voice_config_path if (self.voice_config_path and self.voice_config_path.exists()) else None
        )

        # Try modern piper1-gpl hyphenated flags first, then legacy underscored flags
        flag_variants = (
            ("--output-file", "--length-scale"),
            ("--output_file", "--length_scale"),
        )
        last_err = ""
        for out_flag, len_flag in flag_variants:
            cmd = [
                str(cli_bin),
                "--model",
                str(self.voice_model_path),
                out_flag,
                str(output_wav),
                len_flag,
                str(self.length_scale),
            ]
            if cfg is not None:
                cmd.extend(["--config", str(cfg)])
            completed = subprocess.run(
                cmd,
                input=speakable + "\n",
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
                timeout=60,
                shell=False,
            )
            if completed.returncode == 0 and output_wav.exists() and output_wav.stat().st_size > 44:
                return
            last_err = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError(f"Piper CLI failed: {last_err or 'no audio generated'}")

    def synthesize_to_wav(self, text: str, output_wav: Path) -> Path:
        """Synthesize cleaned speech locally to a WAV file using warm Piper voice."""
        status = self.get_status()
        if not status.ready or self.voice_model_path is None:
            raise RuntimeError(f"Piper TTS is not ready: {status.detail}")

        speakable = strip_markdown_for_speech(text)
        if not speakable:
            raise ValueError("Nothing speakable remained after stripping markdown/code blocks.")

        output_wav.parent.mkdir(parents=True, exist_ok=True)
        has_pkg = self.is_python_package_installed()
        cli_bin = self.find_cli_binary()

        with self._engine_lock:
            # 1. Prefer cached in-process Python PiperVoice (fastest, zero subprocess/JSON issues)
            if has_pkg:
                try:
                    with wave.open(str(output_wav), "wb") as wav_file:
                        self._synthesize_with_python_voice_locked(speakable, wav_file)
                    if output_wav.exists() and output_wav.stat().st_size > 44:
                        self._warmed_up = True
                        return output_wav
                except Exception as exc:
                    if cli_bin is None:
                        raise
                    self._logger.warning("Python PiperVoice failed (%s); falling back to plain-text CLI.", exc)

            # 2. Clean plain-text CLI fallback (never feeds JSON payloads into Piper stdin)
            if cli_bin is not None:
                self._synthesize_via_plain_cli_locked(cli_bin, speakable, output_wav)
                self._warmed_up = True
                return output_wav

            raise RuntimeError("No working Piper TTS backend found.")

    def synthesize_to_bytes(self, text: str) -> bytes:
        """Synthesize cleaned speech directly to WAV bytes (ideal for streaming queues & HTTP)."""
        status = self.get_status()
        if not status.ready or self.voice_model_path is None:
            raise RuntimeError(f"Piper TTS is not ready: {status.detail}")

        speakable = strip_markdown_for_speech(text)
        if not speakable:
            raise ValueError("Nothing speakable remained after stripping markdown/code blocks.")

        # Fast in-memory path when using cached Python PiperVoice (zero disk I/O, zero JSON CLI!)
        if self.is_python_package_installed():
            with self._engine_lock:
                try:
                    buf = io.BytesIO()
                    with wave.open(buf, "wb") as wav_file:
                        self._synthesize_with_python_voice_locked(speakable, wav_file)
                    data = buf.getvalue()
                    if len(data) > 44:
                        self._warmed_up = True
                        return data
                except Exception as exc:
                    if self.find_cli_binary() is None:
                        raise
                    self._logger.warning("In-memory PiperVoice failed (%s); falling back to plain-text CLI.", exc)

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

    def shutdown(self) -> None:
        """Release cached ONNX voice references cleanly."""
        with self._engine_lock:
            self._cached_voice = None
            self._cached_voice_path = None
            self._warmed_up = False
