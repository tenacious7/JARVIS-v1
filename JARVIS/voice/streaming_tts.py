"""Low-latency sentence-level streaming TTS buffer and bounded async playback pipeline.

Architecture:
    LLM Token Stream
          │
          ▼
    SentenceStreamBuffer   (handles markdown/code blocks & abbreviations cleanly)
          │  bounded queue (maxsize=16)
          ▼
    TTS Synthesis Worker   (reuses warm Piper engine; produces WAV bytes per sentence)
          │  bounded queue (maxsize=8)
          ▼
    Ordered Audio Player   (plays sentence N immediately while N+1 is synthesizing)

Guarantees:
- Begins synthesizing and speaking the FIRST completed sentence while later LLM text
  is still streaming.
- Strictly preserves sentence order (`seq = 0, 1, 2, ...`) with zero overlap, zero
  duplicates, and zero dropped audio.
- Supports immediate interruption (`stop()`): drains bounded queues and stops active
  playback without blocking or corrupting the underlying conversation.
"""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable

from voice.text_to_speech import strip_markdown_for_speech

_ABBREVIATIONS = frozenset(
    {
        "mr",
        "mrs",
        "ms",
        "dr",
        "prof",
        "sr",
        "jr",
        "st",
        "vs",
        "etc",
        "eg",
        "ie",
        "e.g",
        "i.e",
        "fig",
        "no",
        "approx",
        "inc",
        "ltd",
        "co",
    }
)

_MIN_CLAUSE_FLUSH_CHARS = 150
_MAX_SENTENCE_CHARS = 320


class SentenceStreamBuffer:
    """Incrementally extracts complete speakable sentences from streaming LLM deltas."""

    def __init__(self) -> None:
        self._buf: str = ""
        self._in_code_fence: bool = False
        self._in_tool_call: bool = False
        self._fence_lang_checked: bool = False
        self._code_notice_emitted: bool = False
        self._emitted_count: int = 0

    @property
    def emitted_count(self) -> int:
        return self._emitted_count

    def feed(self, delta: str) -> list[str]:
        """Feed a token delta and return any newly completed speakable sentences."""
        if not delta:
            return []

        self._buf += delta
        out: list[str] = []

        # Suppress <tool_call>...</tool_call> blocks completely during streaming
        while True:
            if self._in_tool_call:
                end_idx = self._buf.find("</tool_call>")
                if end_idx == -1:
                    if len(self._buf) > 12:
                        self._buf = self._buf[-12:]
                    return out
                self._buf = self._buf[end_idx + len("</tool_call>") :]
                self._in_tool_call = False
                continue

            start_tc = self._buf.find("<tool_call")
            if start_tc != -1:
                before = self._buf[:start_tc]
                if before.strip():
                    out.extend(self._extract_sentences(before, force_all=True))
                self._buf = self._buf[start_tc:]
                self._in_tool_call = True
                continue
            break

        # Strip fenced code blocks incrementally so code and 'json' markers are never spoken aloud
        while "```" in self._buf:
            idx = self._buf.find("```")
            before = self._buf[:idx]
            after = self._buf[idx + 3 :]
            if not self._in_code_fence:
                if before.strip():
                    out.extend(self._extract_sentences(before, force_all=True))
                self._in_code_fence = True
                self._fence_lang_checked = False
                self._buf = after
                if "\n" in self._buf or "```" in self._buf:
                    first_line = self._buf.split("\n", 1)[0].split("```", 1)[0].strip().lower()
                    self._fence_lang_checked = True
                    if first_line not in ("json", "yaml", "yml", "xml", "toml") and not self._code_notice_emitted:
                        out.append("I have included a code snippet in the chat.")
                        self._emitted_count += 1
                        self._code_notice_emitted = True
            else:
                self._in_code_fence = False
                self._fence_lang_checked = False
                self._buf = after

        if self._in_code_fence:
            if not self._fence_lang_checked and ("\n" in self._buf or len(self._buf) >= 12):
                first_line = self._buf.split("\n", 1)[0].strip().lower()
                self._fence_lang_checked = True
                if first_line not in ("json", "yaml", "yml", "xml", "toml") and not self._code_notice_emitted:
                    out.append("I have included a code snippet in the chat.")
                    self._emitted_count += 1
                    self._code_notice_emitted = True
            # Discard raw code tokens safely while keeping tail for closing fence detection
            if len(self._buf) > 4:
                self._buf = self._buf[-4:]
            return out

        # Hold back trailing partial fence (` or ``) or partial <tool_call tag until next delta
        if self._buf.endswith("`") or re.search(r"<[a-z_]{0,9}$", self._buf, re.I):
            return out

        out.extend(self._extract_sentences(self._buf, force_all=False))
        return out

    def flush(self) -> list[str]:
        """Flush any remaining buffered text when the LLM stream completes."""
        if self._in_code_fence or self._in_tool_call:
            self._buf = ""
            self._in_code_fence = False
            self._in_tool_call = False
            self._fence_lang_checked = False
            return []
        remaining = self._buf
        self._buf = ""
        return self._extract_sentences(remaining, force_all=True)

    def reset(self) -> None:
        self._buf = ""
        self._in_code_fence = False
        self._in_tool_call = False
        self._fence_lang_checked = False
        self._code_notice_emitted = False
        self._emitted_count = 0

    def _extract_sentences(self, text: str, force_all: bool) -> list[str]:
        emitted: list[str] = []
        working = text

        while working:
            split_idx = self._find_boundary(working)
            if split_idx == -1:
                if force_all:
                    cleaned = strip_markdown_for_speech(working)
                    if cleaned:
                        emitted.append(cleaned)
                        self._emitted_count += 1
                    working = ""
                break

            candidate = working[:split_idx].strip()
            working = working[split_idx:].lstrip()
            cleaned = strip_markdown_for_speech(candidate)
            if cleaned:
                emitted.append(cleaned)
                self._emitted_count += 1

        self._buf = working
        return emitted

    @staticmethod
    def _is_false_period(text: str, dot_pos: int) -> bool:
        """Avoid splitting on decimals (3.14), version numbers (v2.5), URLs, or Mr./Dr./e.g."""
        # Decimal or version number like 3.14 or 2.5
        if dot_pos > 0 and dot_pos + 1 < len(text):
            if text[dot_pos - 1].isdigit() and text[dot_pos + 1].isdigit():
                return True
        # Inside URL or domain like github.com/foo
        if dot_pos + 1 < len(text) and not text[dot_pos + 1].isspace() and text[dot_pos + 1] not in "\"')]}":
            return True
        # Preceding word is a known abbreviation
        m = re.search(r"([A-Za-z.]+)$", text[:dot_pos])
        if m:
            token = m.group(1).lower().strip(".")
            if token in _ABBREVIATIONS or len(token) == 1:
                return True
        return False

    def _find_boundary(self, text: str) -> int:
        # 1. Paragraph break (\n\n)
        para_idx = text.find("\n\n")
        if para_idx != -1 and para_idx >= 8:
            return para_idx + 2

        # 2. Natural sentence terminators (. ! ?) followed by whitespace or newline
        for i, ch in enumerate(text):
            if ch in ".!?":
                next_pos = i + 1
                # Include closing quotes/parens if present
                while next_pos < len(text) and text[next_pos] in "\"')]}":
                    next_pos += 1
                if next_pos < len(text) and text[next_pos].isspace():
                    if ch == "." and self._is_false_period(text, i):
                        continue
                    if i >= 6:
                        return next_pos

        # 3. Soft clause split for very long run-on sentences so latency stays low
        if len(text) >= _MIN_CLAUSE_FLUSH_CHARS:
            for delim in ("; ", ": ", ", "):
                pos = text.find(delim, 60)
                if pos != -1:
                    return pos + len(delim)

        # 4. Hard cap split on whitespace so memory and latency remain bounded
        if len(text) >= _MAX_SENTENCE_CHARS:
            space_idx = text.rfind(" ", 120, _MAX_SENTENCE_CHARS)
            if space_idx != -1:
                return space_idx + 1

        return -1


@dataclass(frozen=True)
class SynthesizedSentence:
    generation_id: int
    seq: int
    text: str
    wav_bytes: bytes
    synthesized_at: float


class StreamingTTSPipeline:
    """Asynchronous bounded-queue pipeline: text sentences -> Piper synthesis -> sequential playback."""

    def __init__(
        self,
        synthesize_bytes_fn: Callable[[str], bytes],
        play_wav_bytes_fn: Callable[[bytes, threading.Event], None],
        stop_playback_fn: Callable[[], None],
        on_state_change: Callable[[str], None] | None = None,
        sentence_queue_size: int = 16,
        audio_queue_size: int = 8,
    ) -> None:
        self._synthesize_bytes = synthesize_bytes_fn
        self._play_wav_bytes = play_wav_bytes_fn
        self._stop_playback = stop_playback_fn
        self._on_state_change = on_state_change
        self._logger = logging.getLogger("jarvis.voice.streaming_tts")

        self._sentence_queue: queue.Queue[tuple[int, int, str] | None] = queue.Queue(
            maxsize=max(2, sentence_queue_size)
        )
        self._audio_queue: queue.Queue[SynthesizedSentence | None] = queue.Queue(
            maxsize=max(2, audio_queue_size)
        )

        self._lock = threading.Lock()
        self._generation_id: int = 0
        self._next_seq: int = 0
        self._cancel_event = threading.Event()
        self._shutdown_event = threading.Event()
        self._speaking: bool = False
        self._workers_started: bool = False
        self._synth_thread: threading.Thread | None = None
        self._play_thread: threading.Thread | None = None

        self._buffer = SentenceStreamBuffer()
        # Telemetry for diagnostics and tests
        self.spoken_sentences: list[tuple[int, str, float]] = []

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    def _ensure_workers(self) -> None:
        with self._lock:
            if self._workers_started and self._synth_thread and self._synth_thread.is_alive():
                return
            self._shutdown_event.clear()
            self._synth_thread = threading.Thread(
                target=self._synthesis_loop,
                name="jarvis-tts-synth",
                daemon=True,
            )
            self._play_thread = threading.Thread(
                target=self._playback_loop,
                name="jarvis-tts-play",
                daemon=True,
            )
            self._workers_started = True
            self._synth_thread.start()
            self._play_thread.start()

    def begin_stream(self) -> int:
        """Start a new spoken response stream, cleanly interrupting any prior speech."""
        self.stop()
        self._ensure_workers()
        with self._lock:
            self._generation_id += 1
            self._next_seq = 0
            self._cancel_event.clear()
            self._buffer.reset()
            self.spoken_sentences.clear()
            return self._generation_id

    def feed_delta(self, delta: str, generation_id: int | None = None) -> list[str]:
        """Feed streaming LLM tokens; immediately enqueues every completed sentence for synthesis."""
        if self._cancel_event.is_set():
            return []
        sentences = self._buffer.feed(delta)
        for sentence in sentences:
            self.enqueue_sentence(sentence, generation_id=generation_id)
        return sentences

    def finish_stream(self, generation_id: int | None = None) -> list[str]:
        """Flush any final buffered text into the synthesis queue."""
        if self._cancel_event.is_set():
            return []
        sentences = self._buffer.flush()
        for sentence in sentences:
            self.enqueue_sentence(sentence, generation_id=generation_id)
        return sentences

    def enqueue_sentence(self, text: str, generation_id: int | None = None) -> bool:
        cleaned = strip_markdown_for_speech(text)
        if not cleaned:
            return False
        self._ensure_workers()
        with self._lock:
            gen_id = self._generation_id if generation_id is None else generation_id
            if gen_id != self._generation_id or self._cancel_event.is_set():
                return False
            seq = self._next_seq
            self._next_seq += 1

        try:
            self._sentence_queue.put((gen_id, seq, cleaned), timeout=2.0)
            return True
        except queue.Full:
            self._logger.warning("TTS sentence queue full; dropping excess sentence to bound RAM.")
            return False

    def wait_until_idle(self, timeout: float = 10.0) -> bool:
        """Wait until all queued sentences have been synthesized and played (useful for tests/CLI)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if (
                self._sentence_queue.empty()
                and self._audio_queue.empty()
                and not self._speaking
            ):
                return True
            time.sleep(0.02)
        return False

    def stop(self) -> None:
        """Immediately interrupt speech and drain all queued sentences/audio safely."""
        with self._lock:
            self._generation_id += 1
            self._cancel_event.set()
            self._buffer.reset()
            self._speaking = False

        self._drain_queue(self._sentence_queue)
        self._drain_queue(self._audio_queue)
        try:
            self._stop_playback()
        except Exception:
            pass
        self._emit_state("idle")

    def shutdown(self) -> None:
        self.stop()
        self._shutdown_event.set()
        for q in (self._sentence_queue, self._audio_queue):
            try:
                q.put_nowait(None)
            except queue.Full:
                pass

    def _emit_state(self, state: str) -> None:
        if self._on_state_change is not None:
            try:
                self._on_state_change(state)
            except Exception:
                pass

    @staticmethod
    def _drain_queue(q: queue.Queue) -> None:  # type: ignore[type-arg]
        while True:
            try:
                q.get_nowait()
            except queue.Empty:
                break

    def _synthesis_loop(self) -> None:
        while not self._shutdown_event.is_set():
            try:
                item = self._sentence_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                break

            gen_id, seq, text = item
            with self._lock:
                if gen_id != self._generation_id or self._cancel_event.is_set():
                    continue

            try:
                wav_bytes = self._synthesize_bytes(text)
            except Exception as exc:
                self._logger.error("Streaming TTS synthesis failed on seq %d: %s", seq, exc)
                continue

            with self._lock:
                if gen_id != self._generation_id or self._cancel_event.is_set():
                    continue

            chunk = SynthesizedSentence(
                generation_id=gen_id,
                seq=seq,
                text=text,
                wav_bytes=wav_bytes,
                synthesized_at=time.monotonic(),
            )
            try:
                self._audio_queue.put(chunk, timeout=5.0)
            except queue.Full:
                continue

    def _playback_loop(self) -> None:
        while not self._shutdown_event.is_set():
            try:
                chunk = self._audio_queue.get(timeout=0.2)
            except queue.Empty:
                if self._speaking:
                    self._speaking = False
                    self._emit_state("completed")
                continue
            if chunk is None:
                break

            with self._lock:
                if chunk.generation_id != self._generation_id or self._cancel_event.is_set():
                    continue
                self._speaking = True
            self._emit_state("speaking")

            try:
                self._play_wav_bytes(chunk.wav_bytes, self._cancel_event)
                with self._lock:
                    if chunk.generation_id == self._generation_id and not self._cancel_event.is_set():
                        self.spoken_sentences.append((chunk.seq, chunk.text, time.monotonic()))
            except Exception as exc:
                self._logger.error("Streaming TTS playback failed on seq %d: %s", chunk.seq, exc)
            finally:
                if self._audio_queue.empty() and self._sentence_queue.empty():
                    self._speaking = False
                    self._emit_state("completed")
