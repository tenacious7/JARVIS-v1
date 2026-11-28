"""Continuous multi-segment voice recording session manager with VAD & incremental STT.

Supports natural voice conversations:
- Start recording -> continuously capture audio segments
- Pause / Resume multiple times without submitting or discarding earlier segments
- Preserve strict chronological ordering and deduplicate retried segments
- Detect speech vs. silence via lightweight PCM RMS Voice Activity Detection (VAD)
- Incrementally transcribe completed segments via Whisper.cpp without sending each
  chunk to the LLM
- Finish & Send atomically finalizes ONCE, combining all segments into a single
  accurate final transcript (rejecting duplicate submissions)
- Bounded memory buffers so long sessions stay safe on a 6 GB RAM machine
"""

from __future__ import annotations

import array
import hashlib
import io
import math
import threading
import time
import uuid
import wave
from dataclasses import dataclass, field
from typing import Any, Callable

MAX_SEGMENTS_PER_SESSION = 120
MAX_SESSION_AUDIO_BYTES = 32 * 1024 * 1024  # 32 MB cap (~16 min @ 16kHz mono 16-bit)
MAX_CONCURRENT_SESSIONS = 4


@dataclass(frozen=True)
class VadAnalysis:
    """Lightweight PCM energy Voice Activity Detection result."""

    duration_ms: int
    rms_level: float
    peak_level: float
    has_speech: bool
    sample_rate: int
    channels: int


def analyze_wav_vad(wav_bytes: bytes, speech_rms_threshold: float = 0.012) -> VadAnalysis:
    """Inspect a 16-bit PCM WAV buffer for duration and speech activity (zero external deps)."""
    if not wav_bytes or len(wav_bytes) < 44:
        return VadAnalysis(0, 0.0, 0.0, False, 16000, 1)

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate() or 16000
        ch = wf.getnchannels() or 1
        sw = wf.getsampwidth()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)

    duration_ms = int(round((nframes / float(sr)) * 1000.0)) if nframes > 0 else 0
    if not raw or sw != 2:
        return VadAnalysis(duration_ms, 0.0, 0.0, False, sr, ch)

    samples = array.array("h")
    samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
    if not samples:
        return VadAnalysis(duration_ms, 0.0, 0.0, False, sr, ch)

    # Subsample slightly for very long buffers to keep CPU overhead negligible
    step = max(1, len(samples) // 32000)
    sum_sq = 0.0
    peak = 0
    count = 0
    for i in range(0, len(samples), step):
        s = samples[i]
        a = -s if s < 0 else s
        if a > peak:
            peak = a
        norm = s / 32768.0
        sum_sq += norm * norm
        count += 1

    rms = math.sqrt(sum_sq / count) if count else 0.0
    peak_norm = peak / 32768.0
    has_speech = (duration_ms >= 120) and (rms >= speech_rms_threshold or peak_norm >= speech_rms_threshold * 3.5)
    return VadAnalysis(
        duration_ms=duration_ms,
        rms_level=round(rms, 5),
        peak_level=round(peak_norm, 5),
        has_speech=has_speech,
        sample_rate=sr,
        channels=ch,
    )


def concatenate_wav_segments(wav_segments: list[bytes]) -> bytes:
    """Concatenate multiple 16-bit PCM WAV blobs chronologically into one WAV buffer."""
    if not wav_segments:
        return b""
    if len(wav_segments) == 1:
        return wav_segments[0]

    pcm_frames: list[bytes] = []
    target_sr = 16000
    target_ch = 1
    target_sw = 2

    for idx, blob in enumerate(wav_segments):
        with wave.open(io.BytesIO(blob), "rb") as wf:
            if idx == 0:
                target_sr = wf.getframerate() or 16000
                target_ch = wf.getnchannels() or 1
                target_sw = wf.getsampwidth() or 2
            pcm_frames.append(wf.readframes(wf.getnframes()))

    out = io.BytesIO()
    with wave.open(out, "wb") as wf:
        wf.setnchannels(target_ch)
        wf.setsampwidth(target_sw)
        wf.setframerate(target_sr)
        for chunk in pcm_frames:
            wf.writeframes(chunk)
    return out.getvalue()


@dataclass
class RecordedSegment:
    segment_index: int
    wav_bytes: bytes
    sha256: str
    duration_ms: int
    has_speech: bool
    transcript: str = ""
    transcribed: bool = False
    error: str | None = None
    created_at: float = field(default_factory=time.time)


@dataclass
class VoiceRecordingSession:
    """Stateful multi-segment recording session preserving order across pauses/resumes."""

    session_id: str
    state: str = "recording"  # recording | paused | finalizing | completed | cancelled
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    segments: list[RecordedSegment] = field(default_factory=list)
    total_audio_bytes: int = 0
    total_duration_ms: int = 0
    final_transcript: str = ""
    _seen_keys: set[tuple[int, str]] = field(default_factory=set)

    def ordered_segments(self) -> list[RecordedSegment]:
        return sorted(self.segments, key=lambda s: (s.segment_index, s.created_at))

    def to_public_dict(self, merged_partial: str) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "state": self.state,
            "segment_count": len(self.segments),
            "speech_segments": sum(1 for s in self.segments if s.has_speech),
            "total_duration_ms": self.total_duration_ms,
            "partial_transcript": merged_partial,
            "final_transcript": self.final_transcript,
        }


class VoiceSessionManager:
    """Coordinates continuous multi-segment recording, incremental STT, and single-submit finalization."""

    def __init__(
        self,
        transcribe_fn: Callable[[bytes], str],
        merge_fn: Callable[[list[str]], str],
        is_stt_ready_fn: Callable[[], tuple[bool, str]],
    ) -> None:
        self._transcribe_fn = transcribe_fn
        self._merge_fn = merge_fn
        self._is_stt_ready_fn = is_stt_ready_fn
        self._lock = threading.Lock()
        self._sessions: dict[str, VoiceRecordingSession] = {}

    def _evict_finished_if_needed(self) -> None:
        if len(self._sessions) < MAX_CONCURRENT_SESSIONS:
            return
        finished = [
            (s.updated_at, sid)
            for sid, s in self._sessions.items()
            if s.state in ("completed", "cancelled")
        ]
        finished.sort()
        for _, sid in finished[: max(1, len(self._sessions) - MAX_CONCURRENT_SESSIONS + 1)]:
            self._sessions.pop(sid, None)

    def start_session(self) -> VoiceRecordingSession:
        with self._lock:
            self._evict_finished_if_needed()
            sid = f"vs_{uuid.uuid4().hex[:12]}"
            session = VoiceRecordingSession(session_id=sid, state="recording")
            self._sessions[sid] = session
            return session

    def get_session(self, session_id: str) -> VoiceRecordingSession | None:
        with self._lock:
            return self._sessions.get(session_id)

    def pause_session(self, session_id: str) -> tuple[bool, dict[str, Any], str | None]:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return False, {}, f"Recording session '{session_id}' not found."
            if session.state in ("completed", "cancelled", "finalizing"):
                return False, {}, f"Cannot pause session in state '{session.state}'."
            session.state = "paused"
            session.updated_at = time.time()
            partial = self._current_partial_locked(session)
            return True, session.to_public_dict(partial), None

    def resume_session(self, session_id: str) -> tuple[bool, dict[str, Any], str | None]:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return False, {}, f"Recording session '{session_id}' not found."
            if session.state in ("completed", "cancelled", "finalizing"):
                return False, {}, f"Cannot resume session in state '{session.state}'."
            session.state = "recording"
            session.updated_at = time.time()
            partial = self._current_partial_locked(session)
            return True, session.to_public_dict(partial), None

    def cancel_session(self, session_id: str) -> tuple[bool, str]:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return False, f"Recording session '{session_id}' not found."
            session.state = "cancelled"
            session.segments.clear()
            session.total_audio_bytes = 0
            session.updated_at = time.time()
            return True, "Recording session cancelled."

    def append_segment(
        self,
        session_id: str,
        wav_bytes: bytes,
        segment_index: int | None = None,
        transcribe_incrementally: bool = True,
    ) -> tuple[bool, dict[str, Any], str | None]:
        """Append an audio segment in chronological order without submitting to the LLM."""
        if not wav_bytes or len(wav_bytes) < 44:
            return False, {}, "Audio segment is empty or invalid WAV."

        try:
            vad = analyze_wav_vad(wav_bytes)
        except Exception as exc:
            return False, {}, f"Invalid WAV segment: {exc}"

        digest = hashlib.sha256(wav_bytes).hexdigest()

        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return False, {}, f"Recording session '{session_id}' not found."
            if session.state not in ("recording", "paused"):
                return False, {}, f"Recording session is already '{session.state}'."

            idx = len(session.segments) if segment_index is None else int(segment_index)
            dedup_key = (idx, digest)
            if dedup_key in session._seen_keys:
                # Idempotent deduplication prevents duplicate audio segments on retries
                partial = self._current_partial_locked(session)
                payload = session.to_public_dict(partial)
                payload["deduplicated"] = True
                return True, payload, None

            if len(session.segments) >= MAX_SEGMENTS_PER_SESSION:
                return False, {}, "Recording reached the maximum segment limit for one message."
            if session.total_audio_bytes + len(wav_bytes) > MAX_SESSION_AUDIO_BYTES:
                return False, {}, "Recording reached the maximum memory buffer limit (32 MB)."

            seg = RecordedSegment(
                segment_index=idx,
                wav_bytes=wav_bytes,
                sha256=digest,
                duration_ms=vad.duration_ms,
                has_speech=vad.has_speech,
            )
            session.segments.append(seg)
            session._seen_keys.add(dedup_key)
            session.total_audio_bytes += len(wav_bytes)
            session.total_duration_ms += vad.duration_ms
            session.updated_at = time.time()

        # Run incremental transcription outside the session lock so UI stays responsive
        stt_ready, _detail = self._is_stt_ready_fn()
        if transcribe_incrementally and stt_ready and vad.has_speech:
            try:
                text = self._transcribe_fn(wav_bytes)
                with self._lock:
                    seg.transcript = text
                    seg.transcribed = True
            except Exception as exc:
                with self._lock:
                    seg.error = str(exc)

        with self._lock:
            partial = self._current_partial_locked(session)
            payload = session.to_public_dict(partial)
            payload["segment_index"] = seg.segment_index
            payload["segment_has_speech"] = vad.has_speech
            payload["segment_duration_ms"] = vad.duration_ms
            payload["segment_transcript"] = seg.transcript
            payload["deduplicated"] = False
            return True, payload, None

    def finalize_session(self, session_id: str) -> tuple[bool, dict[str, Any], str | None]:
        """Atomically finalize ONCE and return one combined final transcript across all segments."""
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return False, {}, f"Recording session '{session_id}' not found."
            if session.state == "completed":
                return False, {}, "Recording session was already finalized and submitted."
            if session.state == "finalizing":
                return False, {}, "Recording session is already finalizing."
            if session.state == "cancelled":
                return False, {}, "Recording session was cancelled."
            session.state = "finalizing"
            session.updated_at = time.time()
            ordered = session.ordered_segments()

        if not ordered:
            with self._lock:
                session.state = "completed"
                session.final_transcript = ""
            return False, session.to_public_dict(""), "No audio was recorded."

        speech_segments = [s for s in ordered if s.has_speech]
        if not speech_segments:
            with self._lock:
                session.state = "completed"
                session.final_transcript = ""
                session.segments.clear()
                session.total_audio_bytes = 0
            return False, session.to_public_dict(""), "No speech detected in the recording."

        stt_ready, stt_detail = self._is_stt_ready_fn()
        if not stt_ready:
            with self._lock:
                session.state = "paused"  # Keep audio so user isn't forced to re-record after fixing STT
            return False, session.to_public_dict(""), f"Local speech recognition (Whisper.cpp) is not ready: {stt_detail}"

        # Transcribe any remaining untranscribed speech segments in exact chronological order
        for seg in speech_segments:
            if not seg.transcribed:
                try:
                    seg.transcript = self._transcribe_fn(seg.wav_bytes)
                    seg.transcribed = True
                except Exception as exc:
                    seg.error = str(exc)

        transcripts = [s.transcript for s in ordered if s.transcript.strip()]
        combined = self._merge_fn(transcripts)

        # Fallback: if segment-level STT returned empty but we have audio, try once on full merged WAV
        if not combined and speech_segments:
            try:
                merged_wav = concatenate_wav_segments([s.wav_bytes for s in speech_segments])
                combined = self._merge_fn([self._transcribe_fn(merged_wav)])
            except Exception as exc:
                with self._lock:
                    session.state = "completed"
                return False, session.to_public_dict(""), f"Final speech recognition failed: {exc}"

        with self._lock:
            session.final_transcript = combined
            session.state = "completed"
            session.updated_at = time.time()
            # Release raw PCM bytes promptly to keep RAM footprint tiny
            seg_count = len(ordered)
            dur_ms = session.total_duration_ms
            session.segments.clear()
            session.total_audio_bytes = 0

        if not combined:
            return False, {
                "session_id": session_id,
                "state": "completed",
                "text": "",
                "segment_count": seg_count,
                "total_duration_ms": dur_ms,
            }, "No speech could be transcribed from the recording."

        return True, {
            "session_id": session_id,
            "state": "completed",
            "text": combined,
            "segment_count": seg_count,
            "total_duration_ms": dur_ms,
        }, None

    def _current_partial_locked(self, session: VoiceRecordingSession) -> str:
        ordered = session.ordered_segments()
        return self._merge_fn([s.transcript for s in ordered if s.transcript.strip()])
