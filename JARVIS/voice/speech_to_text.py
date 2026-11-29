"""Local offline Speech-to-Text interface for Whisper.cpp with engine reuse and segment merging.

Features:
- Hardware-aware thread capping for low-RAM / GTX 1650 Windows PCs.
- Reuses a local persistent `whisper-server` HTTP daemon when available/configured so
  GGML model weights stay warm in RAM across recording segments instead of cold-starting
  a new process on every chunk.
- Cleanly falls back to `whisper-cli` subprocess invocation without shell=True.
- Provides chronological transcript merging (`merge_transcript_segments`) that preserves
  punctuation, sentence order, and context across pauses while trimming boundary duplicates.
- Never downloads models automatically.
"""

from __future__ import annotations

import logging
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from voice.wake_word import VoiceComponentStatus

try:
    import httpx  # type: ignore
except ImportError:
    httpx = None  # type: ignore

import array
import io
import wave

_WS_RE = re.compile(r"\s+")
_BLANK_AUDIO_RE = re.compile(
    r"^\s*(?:\[(?:BLANK_AUDIO|MUSIC|SILENCE|INAUDIBLE|APPLAUSE|LAUGHTER|NOISE|\s*)\]|\((?:music|upbeat music|silence|applause|laughter|sighs|inaudible|background noise|static|blank audio)\))\s*$",
    re.I,
)
_INLINE_ARTIFACT_RE = re.compile(
    r"(?:\[(?:BLANK_AUDIO|SILENCE|MUSIC|INAUDIBLE|NOISE)\]|\((?:music|upbeat music|silence|applause|laughter|sighs|inaudible|background noise|static|blank audio)\))",
    re.I,
)
_HALLUCINATION_PHRASES = frozenset(
    {
        "thank you for watching",
        "thanks for watching",
        "please subscribe",
        "subtitles by",
        "transcribed by",
        "you",
    }
)


def normalize_wav_pcm(wav_bytes: bytes, target_peak: float = 0.72, max_gain: float = 10.0) -> bytes:
    """Remove DC offset and gently normalize quiet 16-bit mono PCM WAV audio for better Whisper.cpp pickup.

    Leaves audio untouched if it is not 16-bit PCM WAV or if it is pure silence (prevents boosting fan noise).
    """
    if not wav_bytes or len(wav_bytes) < 44:
        return wav_bytes
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
    except Exception:
        return wav_bytes

    if sampwidth != 2 or channels < 1 or not frames:
        return wav_bytes

    samples = array.array("h")
    samples.frombytes(frames)
    n = len(samples)
    if n < 160:
        return wav_bytes

    # Remove DC offset
    mean = sum(samples) / n
    centered = [s - mean for s in samples]
    peak = max(abs(x) for x in centered)

    # Ignore near-silent buffers so we don't amplify static/fan floor into Whisper hallucinations
    if peak < 90.0:
        return wav_bytes

    desired_peak = 32767.0 * max(0.2, min(0.95, target_peak))
    gain = min(max_gain, desired_peak / peak)
    if 0.92 <= gain <= 1.08:
        return wav_bytes

    normalized = array.array(
        "h",
        (max(-32768, min(32767, int(round(x * gain)))) for x in centered),
    )
    out_buf = io.BytesIO()
    with wave.open(out_buf, "wb") as out_wf:
        out_wf.setnchannels(channels)
        out_wf.setsampwidth(2)
        out_wf.setframerate(framerate)
        out_wf.writeframes(normalized.tobytes())
    return out_buf.getvalue()


def clean_whisper_transcript(raw_text: str) -> str:
    """Remove Whisper.cpp blank/noise bracketed artifacts and known silence hallucinations."""
    text = _WS_RE.sub(" ", (raw_text or "").strip())
    if not text or _BLANK_AUDIO_RE.match(text):
        return ""
    text = _INLINE_ARTIFACT_RE.sub("", text).strip()
    text = _WS_RE.sub(" ", text).strip()
    if not text:
        return ""
    normalized_low = re.sub(r"[^\w\s]", "", text).strip().lower()
    if normalized_low in _HALLUCINATION_PHRASES:
        return ""
    return text


def merge_transcript_segments(segments: list[str]) -> str:
    """Combine chronologically ordered partial transcripts into one clean final transcript.

    Preserves sentence order and punctuation across pauses while eliminating accidental
    1-3 word overlaps at chunk boundaries and ignoring Whisper blank-audio markers.
    """
    cleaned_parts: list[str] = []
    for raw in segments:
        text = clean_whisper_transcript(raw)
        if not text:
            continue

        if not cleaned_parts:
            cleaned_parts.append(text)
            continue

        prev = cleaned_parts[-1]
        prev_words = prev.split(" ")
        curr_words = text.split(" ")

        # Trim 1-to-3 word boundary overlap (case/punctuation-insensitive)
        max_overlap = min(3, len(prev_words), len(curr_words))
        overlap_len = 0
        for k in range(max_overlap, 0, -1):
            tail = [re.sub(r"[^\w']", "", w).lower() for w in prev_words[-k:]]
            head = [re.sub(r"[^\w']", "", w).lower() for w in curr_words[:k]]
            if tail and tail == head:
                overlap_len = k
                break

        remainder = " ".join(curr_words[overlap_len:]).strip()
        if not remainder:
            continue

        cleaned_parts.append(remainder)

    return _WS_RE.sub(" ", " ".join(cleaned_parts)).strip()


PRESET_WHISPER_MODELS: tuple[dict[str, str], ...] = (
    {
        "path": "data/models/whisper/ggml-base.en.bin",
        "filename": "ggml-base.en.bin",
        "label": "ggml-base.en.bin (~142 MB · balanced accuracy)",
    },
    {
        "path": "data/models/whisper/ggml-tiny.en.bin",
        "filename": "ggml-tiny.en.bin",
        "label": "ggml-tiny.en.bin (~75 MB · fastest)",
    },
    {
        "path": "data/models/whisper/ggml-small.en.bin",
        "filename": "ggml-small.en.bin",
        "label": "ggml-small.en.bin (~466 MB · high accuracy)",
    },
)


class WhisperCppSTT:
    """Offline Speech-to-Text adapter targeting local whisper.cpp (MIT)."""

    def __init__(self, config: dict[str, Any], project_root: Path) -> None:
        self.project_root = project_root
        self._logger = logging.getLogger("jarvis.voice.stt")
        self.enabled: bool = bool(config.get("enabled", False))
        self.engine: str = str(config.get("engine", "whisper.cpp"))
        self.language: str = str(config.get("language", "en"))

        # Cap thread count sensibly for 6-core/12-thread Ryzen 5 H + limited RAM
        cpu_cores = os.cpu_count() or 4
        requested_threads = int(config.get("threads", 4))
        self.threads: int = max(1, min(requested_threads, max(2, cpu_cores // 2)))
        self.use_gpu: bool = bool(config.get("use_gpu", False))
        self.server_url: str = str(config.get("server_url", "")).strip().rstrip("/")
        self.reuse_server: bool = bool(config.get("reuse_server", True))
        self.server_port: int = int(config.get("server_port", 8178))

        raw_exec = str(config.get("executable_path", "")).strip()
        self.executable_path: Path | None = (
            Path(raw_exec) if raw_exec else self._discover_whisper_binary()
        )
        raw_server_exec = str(config.get("server_executable_path", "")).strip()
        self.server_executable_path: Path | None = (
            Path(raw_server_exec) if raw_server_exec else self._discover_whisper_server_binary()
        )

        raw_model = str(config.get("model_path", "")).strip()
        self.model_path: Path | None = self._resolve_model_path(raw_model) if raw_model else None
        raw_prev = str(config.get("previous_model_path", "data/models/whisper/ggml-tiny.en.bin")).strip()
        self.previous_model_path: Path | None = self._resolve_model_path(raw_prev) if raw_prev else None
        self._fallback_to_installed_model_if_missing()

        self._lock = threading.Lock()
        self._server_proc: subprocess.Popen[bytes] | None = None
        self._active_server_url: str | None = self.server_url or None
        self._http_client: Any = (
            httpx.Client(timeout=45.0) if httpx is not None else None
        )

    def _fallback_to_installed_model_if_missing(self) -> None:
        """If the configured model file is absent on disk, use an already-installed local GGML model instead of failing."""
        if self.model_path is not None and self.model_path.exists() and self.model_path.is_file():
            return
        candidates: list[Path] = []
        if self.previous_model_path is not None:
            candidates.append(self.previous_model_path)
        for preset in PRESET_WHISPER_MODELS:
            candidates.append(self._resolve_model_path(preset["path"]))
        whisper_dir = self.project_root / "data" / "models" / "whisper"
        if whisper_dir.exists():
            candidates.extend(sorted(whisper_dir.glob("*.bin")))
        for cand in candidates:
            if cand.exists() and cand.is_file():
                self._logger.info(
                    "Configured Whisper model %s not found; falling back to installed model %s.",
                    self.model_path,
                    cand.name,
                )
                self.model_path = cand
                return

    def _resolve_model_path(self, raw_path: str) -> Path:
        candidate = Path(raw_path.strip())
        return candidate.resolve() if candidate.is_absolute() else (self.project_root / candidate).resolve()

    def _to_display_path(self, path: Path | None) -> str:
        if path is None:
            return ""
        try:
            return path.resolve().relative_to(self.project_root.resolve()).as_posix()
        except ValueError:
            return str(path)

    def _stop_managed_server_locked(self) -> None:
        if self._server_proc is not None:
            try:
                self._server_proc.terminate()
                self._server_proc.wait(timeout=2.0)
            except Exception:
                try:
                    self._server_proc.kill()
                except Exception:
                    pass
            self._server_proc = None
        if not self.server_url:
            self._active_server_url = None

    def set_model_path(self, model_path: str) -> None:
        """Switch active GGML Whisper model at runtime and restart any warm whisper-server."""
        cleaned = model_path.strip()
        with self._lock:
            new_path = self._resolve_model_path(cleaned) if cleaned else None
            if new_path != self.model_path:
                if self.model_path is not None and new_path is not None:
                    self.previous_model_path = self.model_path
                self.model_path = new_path
                self._stop_managed_server_locked()

    def set_previous_model_path(self, model_path: str) -> None:
        cleaned = model_path.strip()
        with self._lock:
            self.previous_model_path = self._resolve_model_path(cleaned) if cleaned else None

    def list_local_models(self) -> list[dict[str, Any]]:
        """Return locally installed Whisper .bin models plus recommended presets for Settings switching."""
        entries_by_path: dict[str, dict[str, Any]] = {}
        active_rel = self._to_display_path(self.model_path)

        # 1. Include recommended presets first (ensuring ggml-base.en.bin & ggml-tiny.en.bin are always selectable)
        for preset in PRESET_WHISPER_MODELS:
            rel = preset["path"]
            abs_p = self._resolve_model_path(rel)
            installed = abs_p.exists() and abs_p.is_file()
            size_mb = round(abs_p.stat().st_size / (1024 * 1024), 1) if installed else None
            entries_by_path[rel] = {
                "path": rel,
                "filename": preset["filename"],
                "label": preset["label"],
                "installed": installed,
                "size_mb": size_mb,
                "active": rel == active_rel,
            }

        # 2. Scan data/models/whisper/*.bin for any other user-downloaded GGML models
        whisper_dir = self.project_root / "data" / "models" / "whisper"
        if whisper_dir.exists():
            for bin_file in sorted(whisper_dir.glob("*.bin")):
                rel = self._to_display_path(bin_file)
                size_mb = round(bin_file.stat().st_size / (1024 * 1024), 1)
                if rel in entries_by_path:
                    entries_by_path[rel]["installed"] = True
                    entries_by_path[rel]["size_mb"] = size_mb
                    entries_by_path[rel]["active"] = rel == active_rel
                else:
                    entries_by_path[rel] = {
                        "path": rel,
                        "filename": bin_file.name,
                        "label": f"{bin_file.name} ({size_mb} MB)",
                        "installed": True,
                        "size_mb": size_mb,
                        "active": rel == active_rel,
                    }

        # 3. Ensure currently configured custom model path is represented
        if active_rel and active_rel not in entries_by_path:
            installed = self.model_path is not None and self.model_path.exists()
            size_mb = round(self.model_path.stat().st_size / (1024 * 1024), 1) if (installed and self.model_path) else None
            fname = self.model_path.name if self.model_path else active_rel
            entries_by_path[active_rel] = {
                "path": active_rel,
                "filename": fname,
                "label": f"{fname}" + (f" ({size_mb} MB)" if size_mb else ""),
                "installed": installed,
                "size_mb": size_mb,
                "active": True,
            }

        return list(entries_by_path.values())

    @staticmethod
    def _discover_whisper_binary() -> Path | None:
        for candidate in ("whisper-cli", "whisper-cli.exe", "main.exe", "whisper"):
            found = shutil.which(candidate)
            if found:
                return Path(found)
        return None

    @staticmethod
    def _discover_whisper_server_binary() -> Path | None:
        for candidate in ("whisper-server", "whisper-server.exe", "server.exe"):
            found = shutil.which(candidate)
            if found:
                return Path(found)
        return None

    def get_status(self) -> VoiceComponentStatus:
        if not self.enabled:
            return VoiceComponentStatus(
                name="speech_to_text",
                engine=self.engine,
                enabled=False,
                ready=False,
                detail="Disabled in config/voice.yaml",
            )

        if self._active_server_url:
            return VoiceComponentStatus(
                name="speech_to_text",
                engine=f"{self.engine} (persistent server)",
                enabled=True,
                ready=True,
                detail=f"Ready via local whisper-server at {self._active_server_url} (threads={self.threads})",
            )

        has_cli = self.executable_path is not None and self.executable_path.exists()
        has_srv = self.server_executable_path is not None and self.server_executable_path.exists()
        if not has_cli and not has_srv:
            return VoiceComponentStatus(
                name="speech_to_text",
                engine=self.engine,
                enabled=True,
                ready=False,
                detail="whisper.cpp executable not found. Set executable_path in config/voice.yaml.",
            )

        if self.model_path is None or not self.model_path.exists():
            self._fallback_to_installed_model_if_missing()
        if self.model_path is None or not self.model_path.exists():
            return VoiceComponentStatus(
                name="speech_to_text",
                engine=self.engine,
                enabled=True,
                ready=False,
                detail=f"Local GGML Whisper model not found at: {self.model_path}",
            )

        mode = "persistent server + CLI fallback" if has_srv else "CLI"
        return VoiceComponentStatus(
            name="speech_to_text",
            engine=self.engine,
            enabled=True,
            ready=True,
            detail=f"Ready ({self.model_path.name}, {mode}, threads={self.threads})",
        )

    def _ensure_persistent_server(self) -> str | None:
        """Start or reuse a local whisper-server daemon so the GGML model stays loaded."""
        if not self.reuse_server:
            return None
        if self._active_server_url:
            return self._active_server_url
        if (
            self.server_executable_path is None
            or not self.server_executable_path.exists()
            or self.model_path is None
            or not self.model_path.exists()
        ):
            return None

        with self._lock:
            if self._server_proc is not None and self._server_proc.poll() is None:
                return f"http://127.0.0.1:{self.server_port}"

            cmd = [
                str(self.server_executable_path),
                "-m",
                str(self.model_path),
                "-l",
                self.language,
                "-t",
                str(self.threads),
                "--host",
                "127.0.0.1",
                "--port",
                str(self.server_port),
            ]
            if not self.use_gpu:
                cmd.append("-ng")

            try:
                self._server_proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    shell=False,
                )
            except Exception as exc:
                self._logger.debug("Could not launch whisper-server, falling back to CLI: %s", exc)
                self._server_proc = None
                return None

            base_url = f"http://127.0.0.1:{self.server_port}"
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                if self._server_proc.poll() is not None:
                    self._server_proc = None
                    return None
                try:
                    if self._http_client is not None:
                        resp = self._http_client.get(f"{base_url}/", timeout=0.5)
                        if resp.status_code < 500:
                            self._active_server_url = base_url
                            return base_url
                    else:
                        with urllib.request.urlopen(f"{base_url}/", timeout=0.5):
                            self._active_server_url = base_url
                            return base_url
                except Exception:
                    time.sleep(0.15)
            return None

    def _transcribe_via_server(self, server_url: str, wav_bytes: bytes) -> str:
        """Send WAV bytes to the warm local whisper-server `/inference` endpoint."""
        endpoint = f"{server_url}/inference"
        if self._http_client is not None:
            resp = self._http_client.post(
                endpoint,
                files={"file": ("segment.wav", wav_bytes, "audio/wav")},
                data={
                    "response_format": "json",
                    "temperature": "0.0",
                    "temperature_inc": "0.0",
                },
                timeout=45.0,
            )
            resp.raise_for_status()
            data = resp.json()
            return clean_whisper_transcript(str(data.get("text") or ""))

        boundary = f"----JarvisBoundary{uuid.uuid4().hex}"
        mime = mimetypes.guess_type("segment.wav")[0] or "audio/wav"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="response_format"\r\n\r\njson\r\n'
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="temperature"\r\n\r\n0.0\r\n'
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="segment.wav"\r\n'
            f"Content-Type: {mime}\r\n\r\n"
        ).encode("utf-8") + wav_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

        req = urllib.request.Request(
            endpoint,
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=45.0) as resp:
            import json

            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return clean_whisper_transcript(str(data.get("text") or ""))

    def transcribe_wav_bytes(self, wav_bytes: bytes) -> str:
        """Transcribe raw WAV bytes using persistent whisper-server when available, else whisper-cli."""
        status = self.get_status()
        if not status.ready:
            raise RuntimeError(f"Whisper.cpp STT is not ready: {status.detail}")

        prepared_wav = normalize_wav_pcm(wav_bytes)
        srv_url = self._ensure_persistent_server()
        if srv_url:
            try:
                return self._transcribe_via_server(srv_url, prepared_wav)
            except Exception as exc:
                self._logger.warning("whisper-server request failed (%s); falling back to CLI.", exc)
                self._active_server_url = None

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp.write(prepared_wav)
                tmp_path = Path(tmp.name)
            return self.transcribe_wav(tmp_path)
        finally:
            if tmp_path and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def transcribe_wav(self, audio_path: Path) -> str:
        """Transcribe a local WAV file via whisper.cpp subprocess (when configured)."""
        status = self.get_status()
        if not status.ready:
            raise RuntimeError(f"Whisper.cpp STT is not ready: {status.detail}")

        if not audio_path.exists():
            raise FileNotFoundError(f"Audio file not found: {audio_path}")

        srv_url = self._ensure_persistent_server()
        if srv_url:
            try:
                return self._transcribe_via_server(srv_url, audio_path.read_bytes())
            except Exception as exc:
                self._logger.warning("whisper-server file transcription failed (%s); using CLI.", exc)
                self._active_server_url = None

        if self.executable_path is None or self.model_path is None:
            raise RuntimeError(f"Whisper.cpp CLI is not configured: {status.detail}")

        command = [
            str(self.executable_path),
            "-m",
            str(self.model_path),
            "-f",
            str(audio_path),
            "-l",
            self.language,
            "-t",
            str(self.threads),
            "-nt",
        ]
        if not self.use_gpu:
            command.append("-ng")

        with self._lock:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                check=False,
                timeout=60,
                shell=False,
            )
        if completed.returncode != 0:
            raise RuntimeError(f"whisper.cpp failed: {completed.stderr.strip()}")
        return merge_transcript_segments([completed.stdout.strip()])

    def shutdown(self) -> None:
        """Terminate any managed persistent whisper-server process and close HTTP pool."""
        with self._lock:
            if self._server_proc is not None:
                try:
                    self._server_proc.terminate()
                    self._server_proc.wait(timeout=2.0)
                except Exception:
                    try:
                        self._server_proc.kill()
                    except Exception:
                        pass
                self._server_proc = None
            self._active_server_url = None
            if self._http_client is not None:
                try:
                    self._http_client.close()
                except Exception:
                    pass
                self._http_client = None
