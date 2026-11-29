"""Phase 5 regression tests: continuous multi-segment voice, streaming TTS, all 28 MCP tools,
concurrency/caching, real web_search/fetch_webpage, browser opening, and local HTTP APIs.

Note: Tests that invoke Windows-only OS hooks (os.startfile, Win32 media keys, Spotify desktop)
mock only the OS boundary on Linux; live Windows execution is verified on the target Windows host.
"""

from __future__ import annotations

import io
import json
import math
import os
import shutil
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any
from unittest import mock

JARVIS_ROOT = Path(__file__).resolve().parent.parent
if str(JARVIS_ROOT) not in sys.path:
    sys.path.insert(0, str(JARVIS_ROOT))

from agents.desktop.desktop_tools import DesktopAgentPlugin
from agents.web.search_tools import (
    WebSearchAgentPlugin,
    _DuckDuckGoHTMLParser,
    _WebpageTextExtractor,
    _decode_ddg_url,
    validate_public_http_url,
)
from ai.llm_client import BaseLLMProvider, ChatResponse, LocalModelInfo, StreamChunk
from core.intent_router import IntentRouter
from core.orchestrator import JarvisOrchestrator
from mcp.tool_registry import ToolDefinition
from security.permission_manager import PermissionTier
from server.web_server import run_server_in_background
from voice.recording_session import (
    VoiceSessionManager,
    analyze_wav_vad,
    concatenate_wav_segments,
)
from voice.speech_to_text import merge_transcript_segments
from voice.streaming_tts import SentenceStreamBuffer, StreamingTTSPipeline
from voice.text_to_speech import PiperTTS


class _StubLLMProvider(BaseLLMProvider):
    """Lightweight offline LLM provider stub so Phase 5 tests never depend on running Ollama."""

    provider_name = "ollama"

    def is_service_running(self) -> bool:
        return True

    def get_service_version(self) -> str | None:
        return "0.5.7"

    def list_models(self) -> list[LocalModelInfo]:
        return [LocalModelInfo(name="qwen2.5:3b", size_bytes=1_950_000_000, family="qwen2")]

    def chat(self, model: str, messages: list[dict[str, Any]], options: dict[str, Any] | None = None) -> ChatResponse:
        return ChatResponse(content="Stub reply.", model=model, provider=self.provider_name)

    def chat_stream(self, model: str, messages: list[dict[str, Any]], options=None, cancel_event=None):
        yield StreamChunk(delta="Stub reply.", done=True, model=model)


def _create_isolated_orchestrator() -> tuple[Path, JarvisOrchestrator]:
    temp_dir = Path(tempfile.mkdtemp(prefix="jarvis_phase5_test_"))
    shutil.copytree(JARVIS_ROOT / "config", temp_dir / "config")
    shutil.copytree(JARVIS_ROOT / "web", temp_dir / "web")
    orch = JarvisOrchestrator(project_root=temp_dir, llm_provider=_StubLLMProvider())
    orch.initialize()
    return temp_dir, orch


def _make_pcm_wav(duration_s: float = 0.35, freq_hz: float = 440.0, amplitude: float = 0.35, sample_rate: int = 16000) -> bytes:
    """Generate a valid 16-bit mono PCM WAV buffer (speech-like tone or silence)."""
    n_frames = max(1, int(duration_s * sample_rate))
    samples = bytearray()
    for i in range(n_frames):
        if amplitude <= 0.0:
            val = 0
        else:
            val = int(max(-32767, min(32767, math.sin(2.0 * math.pi * freq_hz * (i / sample_rate)) * amplitude * 32767)))
        samples.extend(struct.pack("<h", val))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(samples))
    return buf.getvalue()


class TestContinuousVoiceRecording(unittest.TestCase):
    """Verify multi-segment continuous recording, pause/resume preservation, VAD, and single finalization."""

    def test_vad_distinguishes_speech_and_silence_and_concatenates_wav(self) -> None:
        speech_wav = _make_pcm_wav(duration_s=0.35, amplitude=0.35)
        silent_wav = _make_pcm_wav(duration_s=0.35, amplitude=0.0)

        speech_vad = analyze_wav_vad(speech_wav)
        silent_vad = analyze_wav_vad(silent_wav)

        self.assertTrue(speech_vad.has_speech)
        self.assertGreater(speech_vad.rms_level, 0.1)
        self.assertFalse(silent_vad.has_speech)
        self.assertLess(silent_vad.rms_level, 0.001)

        merged = concatenate_wav_segments([speech_wav, speech_wav])
        merged_vad = analyze_wav_vad(merged)
        self.assertGreaterEqual(merged_vad.duration_ms, 650)

    def test_merge_transcript_segments_chronological_and_deduplicates_boundary_overlap(self) -> None:
        merged = merge_transcript_segments(
            [
                "Hey Jarvis, check my system",
                "my system memory usage.",
                "[BLANK_AUDIO]",
                "And also list the top processes",
            ]
        )
        self.assertEqual(merged, "Hey Jarvis, check my system memory usage. And also list the top processes")

    def test_multi_pause_resume_preserves_order_and_submits_once_on_finalize(self) -> None:
        seg_a = _make_pcm_wav(duration_s=0.30, freq_hz=300.0, amplitude=0.3)
        seg_b = _make_pcm_wav(duration_s=0.30, freq_hz=500.0, amplitude=0.3)
        seg_c = _make_pcm_wav(duration_s=0.30, freq_hz=700.0, amplitude=0.3)

        transcript_map = {
            seg_a: "First I want to check RAM usage.",
            seg_b: "Second, pause and think about CPU load.",
            seg_c: "Finally show me disk space.",
        }
        transcribe_calls: list[int] = []

        def fake_transcribe(wav_bytes: bytes) -> str:
            transcribe_calls.append(len(wav_bytes))
            return transcript_map[wav_bytes]

        mgr = VoiceSessionManager(
            transcribe_fn=fake_transcribe,
            merge_fn=merge_transcript_segments,
            is_stt_ready_fn=lambda: (True, "ready"),
        )

        sess = mgr.start_session()
        sid = sess.session_id

        # Segment 0
        ok, p0, err = mgr.append_segment(sid, seg_a, segment_index=0)
        self.assertTrue(ok, err)
        self.assertEqual(p0["segment_count"], 1)
        self.assertEqual(p0["partial_transcript"], "First I want to check RAM usage.")

        # Pause #1 — must NOT submit or complete
        ok, paused1, err = mgr.pause_session(sid)
        self.assertTrue(ok, err)
        self.assertEqual(paused1["state"], "paused")
        self.assertEqual(paused1["final_transcript"], "")

        # Resume #1 and append Segment 1
        ok, resumed1, err = mgr.resume_session(sid)
        self.assertTrue(ok, err)
        self.assertEqual(resumed1["state"], "recording")
        ok, p1, err = mgr.append_segment(sid, seg_b, segment_index=1)
        self.assertTrue(ok, err)
        self.assertEqual(p1["segment_count"], 2)

        # Retry identical Segment 1 -> idempotent deduplication
        ok, dup, err = mgr.append_segment(sid, seg_b, segment_index=1)
        self.assertTrue(ok, err)
        self.assertTrue(dup["deduplicated"])
        self.assertEqual(dup["segment_count"], 2)

        # Pause #2 and Resume #2 and append Segment 2
        self.assertTrue(mgr.pause_session(sid)[0])
        self.assertTrue(mgr.resume_session(sid)[0])
        ok, p2, err = mgr.append_segment(sid, seg_c, segment_index=2)
        self.assertTrue(ok, err)
        self.assertEqual(p2["segment_count"], 3)

        # Finish & Send — single combined chronological transcript
        ok, fin, err = mgr.finalize_session(sid)
        self.assertTrue(ok, err)
        self.assertEqual(fin["state"], "completed")
        self.assertEqual(
            fin["text"],
            "First I want to check RAM usage. Second, pause and think about CPU load. Finally show me disk space.",
        )
        self.assertEqual(len(transcribe_calls), 3)

        # Duplicate finalize must be rejected
        ok2, _fin2, err2 = mgr.finalize_session(sid)
        self.assertFalse(ok2)
        self.assertIn("already finalized", (err2 or "").lower())

    def test_empty_or_silent_recording_fails_gracefully(self) -> None:
        mgr = VoiceSessionManager(
            transcribe_fn=lambda _b: "should not run",
            merge_fn=merge_transcript_segments,
            is_stt_ready_fn=lambda: (True, "ready"),
        )
        # Empty session
        s_empty = mgr.start_session()
        ok, _payload, err = mgr.finalize_session(s_empty.session_id)
        self.assertFalse(ok)
        self.assertIn("no audio", (err or "").lower())

        # Silent-only session
        s_silent = mgr.start_session()
        silent_wav = _make_pcm_wav(duration_s=0.35, amplitude=0.0)
        ok_seg, seg_payload, _ = mgr.append_segment(s_silent.session_id, silent_wav, segment_index=0)
        self.assertTrue(ok_seg)
        self.assertFalse(seg_payload["segment_has_speech"])
        ok_fin, _fin_payload, err_fin = mgr.finalize_session(s_silent.session_id)
        self.assertFalse(ok_fin)
        self.assertIn("no speech", (err_fin or "").lower())


class TestStreamingTTSPipeline(unittest.TestCase):
    """Verify sentence-level streaming TTS starts before LLM finishes, keeps order, and interrupts cleanly."""

    def test_sentence_buffer_handles_abbreviations_decimals_and_code_blocks(self) -> None:
        buf = SentenceStreamBuffer()
        emitted: list[str] = []
        stream_tokens = [
            "Dr. Smith tested ",
            "version 3.14 on Windows. ",
            "Here is an example:\n```python\nprint('hello')\n```\n",
            "It runs very smoothly!",
        ]
        for tok in stream_tokens:
            emitted.extend(buf.feed(tok))
        emitted.extend(buf.flush())

        self.assertEqual(emitted[0], "Dr. Smith tested version 3.14 on Windows.")
        self.assertIn("I have included a code snippet in the chat.", emitted)
        self.assertEqual(emitted[-1], "It runs very smoothly!")
        self.assertFalse(any("print(" in s for s in emitted))

    def test_first_sentence_plays_before_llm_finishes_in_strict_order(self) -> None:
        play_events: list[tuple[str, float, float]] = []
        overlap_detected = False
        currently_playing = False
        lock = threading.Lock()
        first_sentence_started = threading.Event()

        def fake_synthesize(text: str) -> bytes:
            time.sleep(0.02)
            return text.encode("utf-8")

        def fake_play(wav_bytes: bytes, cancel_event: threading.Event) -> None:
            nonlocal overlap_detected, currently_playing
            text = wav_bytes.decode("utf-8")
            start = time.monotonic()
            with lock:
                if currently_playing:
                    overlap_detected = True
                currently_playing = True
            first_sentence_started.set()
            deadline = time.monotonic() + 0.08
            while time.monotonic() < deadline and not cancel_event.is_set():
                time.sleep(0.01)
            end = time.monotonic()
            with lock:
                currently_playing = False
                play_events.append((text, start, end))

        pipeline = StreamingTTSPipeline(
            synthesize_bytes_fn=fake_synthesize,
            play_wav_bytes_fn=fake_play,
            stop_playback_fn=lambda: None,
        )
        try:
            gen_id = pipeline.begin_stream()
            pipeline.feed_delta("First sentence finishes quickly. ", generation_id=gen_id)
            self.assertTrue(first_sentence_started.wait(timeout=2.0))
            first_play_start = time.monotonic()

            time.sleep(0.12)
            pipeline.feed_delta("Second sentence arrives later. ", generation_id=gen_id)
            time.sleep(0.05)
            pipeline.feed_delta("Third and final sentence.", generation_id=gen_id)
            llm_finish_ts = time.monotonic()
            pipeline.finish_stream(generation_id=gen_id)

            self.assertTrue(pipeline.wait_until_idle(timeout=5.0))
            self.assertFalse(overlap_detected, "Audio sentences overlapped during playback")
            self.assertLess(first_play_start, llm_finish_ts)
            self.assertEqual(
                [t for t, _, _ in play_events],
                [
                    "First sentence finishes quickly.",
                    "Second sentence arrives later.",
                    "Third and final sentence.",
                ],
            )
            self.assertEqual([seq for seq, _, _ in pipeline.spoken_sentences], [0, 1, 2])
        finally:
            pipeline.shutdown()

    def test_immediate_interruption_stops_and_drains_queue_cleanly(self) -> None:
        started_playing = threading.Event()
        stop_hook_called = threading.Event()
        completed_texts: list[str] = []

        def fake_play(wav_bytes: bytes, cancel_event: threading.Event) -> None:
            started_playing.set()
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                if cancel_event.is_set():
                    return
                time.sleep(0.01)
            completed_texts.append(wav_bytes.decode("utf-8"))

        pipeline = StreamingTTSPipeline(
            synthesize_bytes_fn=lambda s: s.encode("utf-8"),
            play_wav_bytes_fn=fake_play,
            stop_playback_fn=stop_hook_called.set,
        )
        try:
            gen_id = pipeline.begin_stream()
            pipeline.feed_delta(
                "Sentence one is long and currently speaking. Sentence two should never play. Sentence three should also be cancelled.",
                generation_id=gen_id,
            )
            pipeline.finish_stream(generation_id=gen_id)
            self.assertTrue(started_playing.wait(timeout=2.0))

            t0 = time.monotonic()
            pipeline.stop()
            stop_elapsed = time.monotonic() - t0

            self.assertLess(stop_elapsed, 0.3)
            self.assertTrue(stop_hook_called.is_set())
            time.sleep(0.08)
            self.assertEqual(completed_texts, [])

            # Verify pipeline remains healthy for the next turn after interruption
            started_playing.clear()
            gen2 = pipeline.begin_stream()
            pipeline.feed_delta("Fresh turn works cleanly.", generation_id=gen2)
            pipeline.finish_stream(generation_id=gen2)
            self.assertTrue(started_playing.wait(timeout=1.0))
        finally:
            pipeline.shutdown()

    def test_piper_tts_caches_python_voice_model_across_sentences(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            model_file = root / "voice.onnx"
            model_file.write_bytes(b"fake-onnx")

            load_calls = 0

            class FakePiperVoice:
                @staticmethod
                def load(_path: str) -> "FakePiperVoice":
                    nonlocal load_calls
                    load_calls += 1
                    return FakePiperVoice()

                def synthesize(self, _text: str, wf: wave.Wave_write) -> None:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(b"\x00\x00" * 160)

            tts = PiperTTS(
                config={"enabled": True, "voice_model_path": "voice.onnx"},
                project_root=root,
            )
            fake_module = mock.MagicMock(PiperVoice=FakePiperVoice)
            with (
                mock.patch.object(PiperTTS, "find_cli_binary", return_value=None),
                mock.patch.object(PiperTTS, "is_python_package_installed", return_value=True),
                mock.patch.dict(sys.modules, {"piper": fake_module}),
            ):
                ok_warm, _detail = tts.warmup()
                self.assertTrue(ok_warm)
                wav1 = tts.synthesize_to_bytes("First sentence.")
                wav2 = tts.synthesize_to_bytes("Second sentence.")
                self.assertTrue(wav1.startswith(b"RIFF"))
                self.assertTrue(wav2.startswith(b"RIFF"))
                self.assertEqual(load_calls, 1, "Piper ONNX model should load only once and stay cached")


class TestAllRegisteredToolsExecution(unittest.TestCase):
    """Exercise EVERY registered MCP tool through the real MCPManager execution path."""

    def setUp(self) -> None:
        self.temp_dir, self.orch = _create_isolated_orchestrator()
        self.ws_dir = self.temp_dir / "data" / "workspace"
        self.ws_dir.mkdir(parents=True, exist_ok=True)
        self.sample_file = self.ws_dir / "phase5_sample.txt"
        self.sample_file.write_text("Jarvis Phase 5 test line\nSecond line\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.orch.shutdown()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_every_registered_tool_executes_through_mcp_manager(self) -> None:
        tools = self.orch.mcp.registry.list_tools()
        tool_names = {t.name for t in tools}
        self.assertGreaterEqual(len(tool_names), 30, f"Expected >=30 registered tools, found {len(tool_names)}: {sorted(tool_names)}")

        sample_args: dict[str, dict] = {
            # Builtin meta tool
            "list_available_tools": {},
            # System & Process (10 tools)
            "get_system_summary": {},
            "get_local_time": {},
            "get_cpu_usage": {},
            "get_memory_usage": {},
            "get_gpu_status": {},
            "get_disk_usage": {},
            "get_top_processes": {"sort_by": "memory", "limit": 5},
            "get_top_memory_processes": {"limit": 5},
            "inspect_process": {"pid": os.getpid()},
            "stop_process": {"pid": 999999, "process_name": "nonexistent_test_proc"},
            # Filesystem (7 tools, all confined to temp workspace)
            "list_files": {"path": str(self.ws_dir)},
            "search_files": {"query": "*.txt", "path": str(self.ws_dir)},
            "read_text_file": {"path": str(self.sample_file)},
            "create_text_file": {"path": str(self.ws_dir / "created.txt"), "content": "hello phase 5"},
            "rename_file": {"path": str(self.ws_dir / "created.txt"), "new_name": "renamed.txt"},
            "move_file": {"path": str(self.ws_dir / "renamed.txt"), "destination_path": str(self.ws_dir / "moved.txt")},
            "delete_file": {"path": str(self.ws_dir / "moved.txt")},
            # Desktop, Media & Spotify (10 tools; OS launch hooks mocked cleanly on Linux)
            "list_installed_apps": {"filter": ""},
            "open_application": {"app_name": "notepad"},
            "spotify_control": {"action": "pause"},
            "spotify_status": {},
            "spotify_devices": {},
            "open_folder": {"path": str(self.ws_dir)},
            "open_file": {"path": str(self.sample_file)},
            "open_website": {"url": "https://example.com"},
            "browser_open_url": {"url": "https://example.com"},
            "media_control": {"action": "play_pause"},
            # Web (2 tools)
            "web_search": {"query": "python release", "max_results": 3},
            "fetch_webpage": {"url": "https://example.com"},
            # Reference-adapted & utility tools (7 tools)
            "calculator": {"expression": "12 * 8 + sqrt(16)"},
            "get_weather": {"location": "Tokyo"},
            "get_world_news": {"topic": "world", "limit": 2},
            "open_world_monitor": {},
            "convert_units": {"value": 10, "from_unit": "km", "to_unit": "miles"},
            "manage_notes": {"action": "list"},
            "clipboard_tool": {"action": "write", "text": "jarvis clipboard test"},
            "ascii_draw": {"mode": "box", "text": "JARVIS", "style": "rounded"},
            # Chrome DOM browser automation (11 tools)
            "list_chrome_profiles": {},
            "browser_open_chrome": {"profile": "Default"},
            "browser_list_tabs": {},
            "browser_new_tab": {"url": "https://example.com"},
            "browser_switch_tab": {"target": "1"},
            "browser_close_tab": {"target": "current"},
            "browser_search": {"query": "FastAPI", "new_tab": True},
            "browser_read_page": {"question": "What is on this page?"},
            "browser_click": {"target": "1"},
            "browser_type": {"text": "hello", "target": "search"},
            "browser_scroll": {"direction": "down"},
            "ai_chat_control": {"app": "chatgpt", "action": "open"},
            "web_app_control": {"app": "youtube", "action": "open"},
            "desktop_window_control": {"action": "focus", "app_name": "notepad"},
        }

        self.assertEqual(set(sample_args.keys()), tool_names, f"Tool mismatch: missing={sorted(tool_names - set(sample_args.keys()))}, extra={sorted(set(sample_args.keys()) - tool_names)}")

        fake_search_html = (
            b'<html><body><a class="result__a" href="https://example.org/python">Python Docs</a>'
            b'<div class="result__snippet">Official Python documentation.</div></body></html>'
        )
        fake_page_html = (
            b"<html><head><title>Example Page</title></head><body><p>Hello readable content.</p></body></html>"
        )
        fake_rss = (
            b"<rss><channel><item><title>Global Science Milestone</title>"
            b"<description>Breakthrough achieved.</description><link>https://example.org/news</link></item></channel></rss>"
        )

        def fake_http_request(_self: Any, method: str, url: str, **_kwargs: Any) -> tuple[int, dict[str, str], bytes]:
            if "duckduckgo.com" in url:
                return 200, {"content-type": "text/html"}, fake_search_html
            return 200, {"content-type": "text/html"}, fake_page_html

        def fake_util_http_get(_self: Any, url: str, timeout: float = 8.0) -> bytes:
            if "geocoding-api.open-meteo.com" in url:
                return b'{"results":[{"name":"Tokyo","country":"Japan","latitude":35.68,"longitude":139.69}]}'
            if "api.open-meteo.com" in url:
                return b'{"current":{"temperature_2m":21.5,"apparent_temperature":21.0,"relative_humidity_2m":55,"weather_code":1,"wind_speed_10m":11.2}}'
            return fake_rss

        with (
            mock.patch("agents.desktop.desktop_tools.webbrowser.open", return_value=True),
            mock.patch("agents.utilities.utility_tools.webbrowser.open", return_value=True),
            mock.patch("agents.utilities.utility_tools.UtilitiesAgentPlugin._http_get", fake_util_http_get),
            mock.patch("agents.desktop.desktop_tools.subprocess.Popen", return_value=mock.MagicMock(pid=1234)),
            mock.patch("agents.desktop.desktop_tools.shutil.which", return_value="/usr/bin/notepad"),
            mock.patch("agents.desktop.desktop_tools.platform.system", return_value="Linux"),
            mock.patch("agents.web.search_tools.validate_public_http_url", return_value=(True, "https://example.com", "")),
            mock.patch("agents.web.search_tools.WebSearchAgentPlugin._http_request", fake_http_request),
            mock.patch("agents.web.chrome_dom_controller.ChromeDOMController.find_chrome_executable", return_value=None),
            mock.patch("agents.web.chrome_dom_controller.ChromeDOMController.is_cdp_available", return_value=False),
        ):
            ordered_names = [
                "list_available_tools",
                "get_system_summary",
                "get_local_time",
                "get_cpu_usage",
                "get_memory_usage",
                "get_gpu_status",
                "get_disk_usage",
                "get_top_processes",
                "get_top_memory_processes",
                "inspect_process",
                "list_files",
                "search_files",
                "read_text_file",
                "create_text_file",
                "rename_file",
                "move_file",
                "delete_file",
                "list_installed_apps",
                "open_application",
                "spotify_control",
                "spotify_status",
                "spotify_devices",
                "open_folder",
                "open_file",
                "open_website",
                "browser_open_url",
                "media_control",
                "web_search",
                "fetch_webpage",
                "calculator",
                "get_weather",
                "get_world_news",
                "open_world_monitor",
                "convert_units",
                "manage_notes",
                "clipboard_tool",
                "ascii_draw",
                "list_chrome_profiles",
                "browser_open_chrome",
                "browser_list_tabs",
                "browser_new_tab",
                "browser_switch_tab",
                "browser_close_tab",
                "browser_search",
                "browser_read_page",
                "browser_click",
                "browser_type",
                "browser_scroll",
                "ai_chat_control",
                "web_app_control",
                "desktop_window_control",
                "stop_process",
            ]

            for name in ordered_names:
                tool_def = self.orch.mcp.registry.get(name)
                self.assertIsNotNone(tool_def, f"Tool '{name}' missing from registry")
                args = sample_args[name]

                unconfirmed = self.orch.mcp.execute_tool(name, args, user_confirmed=False)
                if tool_def.permission_tier == PermissionTier.READ_ONLY:
                    self.assertTrue(
                        unconfirmed.success,
                        f"Read-only tool '{name}' failed unexpectedly: {unconfirmed.error}",
                    )
                else:
                    self.assertTrue(
                        unconfirmed.requires_confirmation,
                        f"Guarded tool '{name}' did not enforce confirmation!",
                    )
                    confirmed_res = self.orch.mcp.execute_tool(name, args, user_confirmed=True)
                    if name == "stop_process":
                        self.assertFalse(confirmed_res.requires_confirmation)
                        self.assertIsInstance(confirmed_res.success, bool)
                    elif name == "media_control":
                        self.assertFalse(confirmed_res.requires_confirmation)
                    else:
                        self.assertTrue(
                            confirmed_res.success,
                            f"Confirmed tool '{name}' failed: {confirmed_res.error}",
                        )


class TestToolExecutionPerformance(unittest.TestCase):
    """Verify concurrent read-only batch execution, short-TTL read-only cache, and timeouts."""

    def setUp(self) -> None:
        self.temp_dir, self.orch = _create_isolated_orchestrator()

    def tearDown(self) -> None:
        self.orch.shutdown()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_concurrent_read_only_batch_runs_in_parallel(self) -> None:
        def slow_read_a(_args: dict) -> dict:
            time.sleep(0.16)
            return {"tool": "a"}

        def slow_read_b(_args: dict) -> dict:
            time.sleep(0.16)
            return {"tool": "b"}

        self.orch.mcp.register_tool(
            ToolDefinition("test_slow_read_a", "slow read a", {}, PermissionTier.READ_ONLY, "test", slow_read_a)
        )
        self.orch.mcp.register_tool(
            ToolDefinition("test_slow_read_b", "slow read b", {}, PermissionTier.READ_ONLY, "test", slow_read_b)
        )

        t0 = time.monotonic()
        results = self.orch.mcp.execute_batch(
            [("test_slow_read_a", {}), ("test_slow_read_b", {})],
            user_confirmed=False,
        )
        elapsed = time.monotonic() - t0

        self.assertEqual(len(results), 2)
        self.assertTrue(all(r.success for r in results))
        self.assertEqual(results[0].output, {"tool": "a"})
        self.assertEqual(results[1].output, {"tool": "b"})
        self.assertLess(elapsed, 0.29, f"Expected parallel execution < 0.29s, took {elapsed:.3f}s")

    def test_read_only_cache_hits_and_never_caches_mutating_or_time(self) -> None:
        calls = {"mut": 0}

        def mut_handler(_args: dict) -> dict:
            calls["mut"] += 1
            return {"count": calls["mut"]}

        self.orch.mcp.register_tool(
            ToolDefinition("test_no_cache_mut", "mutating", {}, PermissionTier.REQUIRES_CONFIRMATION, "test", mut_handler)
        )

        # Allowlisted read-only tool hits short-TTL cache on second identical call
        r1 = self.orch.mcp.execute_tool("list_available_tools", {})
        r2 = self.orch.mcp.execute_tool("list_available_tools", {})
        self.assertTrue(r1.success and r2.success)
        self.assertFalse(r1.cached)
        self.assertTrue(r2.cached, "Allowlisted read-only tool should hit short-TTL cache")

        # Mutating tools must NEVER be cached
        m1 = self.orch.mcp.execute_tool("test_no_cache_mut", {}, user_confirmed=True)
        m2 = self.orch.mcp.execute_tool("test_no_cache_mut", {}, user_confirmed=True)
        self.assertTrue(m1.success and m2.success)
        self.assertFalse(m2.cached)
        self.assertEqual(calls["mut"], 2, "Mutating tools must never be cached")

        # get_local_time must NEVER be cached
        t1 = self.orch.mcp.execute_tool("get_local_time", {})
        t2 = self.orch.mcp.execute_tool("get_local_time", {})
        self.assertTrue(t1.success and t2.success)
        self.assertFalse(t2.cached)

    def test_tool_timeout_returns_clean_error(self) -> None:
        def stuck_tool(_args: dict) -> dict:
            time.sleep(0.5)
            return {"done": True}

        self.orch.mcp.register_tool(
            ToolDefinition("test_timeout_tool", "hangs", {}, PermissionTier.READ_ONLY, "test", stuck_tool)
        )
        res = self.orch.mcp.executor.execute("test_timeout_tool", {}, timeout_seconds=0.08)
        self.assertFalse(res.success)
        self.assertIn("timed out", (res.error or "").lower())


class TestWebSearchFetchAndBrowser(unittest.TestCase):
    """Verify real web_search providers, fetch_webpage SSRF/redirect guards, browser_open_url, and routing."""

    def test_ddg_html_parser_decodes_real_urls_titles_snippets(self) -> None:
        html = """
        <div class="result">
          <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org%2F3%2F&rut=abc">Python 3 Documentation</a>
          <a class="result__snippet">Official docs for Python 3.</a>
        </div>
        """
        parser = _DuckDuckGoHTMLParser()
        parser.feed(html)
        results = parser.finalize()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["title"], "Python 3 Documentation")
        self.assertEqual(results[0]["url"], "https://docs.python.org/3/")
        self.assertEqual(results[0]["source"], "docs.python.org")
        self.assertIn("Official docs", results[0]["snippet"])
        self.assertEqual(_decode_ddg_url("//duckduckgo.com/l/?uddg=https%3A%2F%2Fgithub.com%2F"), "https://github.com/")

    def test_webpage_text_extractor_strips_scripts_and_styles(self) -> None:
        html = """
        <html>
          <head><title>Jarvis Docs</title><style>body{color:red;}</style></head>
          <body>
            <script>alert('xss')</script>
            <h1>Welcome</h1>
            <p>Local-first personal AI assistant.</p>
          </body>
        </html>
        """
        ext = _WebpageTextExtractor()
        ext.feed(html)
        title, text = ext.result()
        self.assertEqual(title, "Jarvis Docs")
        self.assertIn("Welcome", text)
        self.assertIn("Local-first personal AI assistant.", text)
        self.assertNotIn("alert", text)
        self.assertNotIn("color:red", text)

    def test_ssrf_and_unsafe_url_validation(self) -> None:
        blocked_urls = [
            "http://127.0.0.1:8765/api/status",
            "http://localhost/admin",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.1/router",
            "http://192.168.1.1/",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "https://user:pass@example.com/",
        ]
        for bad in blocked_urls:
            ok, _norm, err = validate_public_http_url(bad, resolve_dns=False)
            self.assertFalse(ok, f"Expected SSRF guard to block '{bad}'")
            self.assertTrue(bool(err))

        # Redirect to loopback must also be blocked during fetch_webpage
        plugin = WebSearchAgentPlugin(enabled=True)
        try:
            with (
                mock.patch("agents.web.search_tools.validate_public_http_url", side_effect=[
                    (True, "https://public.example/start", ""),
                    (False, "", "Blocked private, loopback, or reserved IP address '127.0.0.1'."),
                ]),
                mock.patch.object(
                    plugin,
                    "_http_request",
                    return_value=(302, {"location": "http://127.0.0.1:8765/secret"}, b""),
                ),
            ):
                with self.assertRaises(ValueError) as ctx:
                    plugin.tool_fetch_webpage({"url": "https://public.example/start"})
                self.assertIn("blocked", str(ctx.exception).lower())
        finally:
            plugin.close()

    def test_browser_url_validator_blocks_dangerous_schemes_and_normalizes_domains(self) -> None:
        norm = DesktopAgentPlugin.validate_and_normalize_web_url("github.com/openai")
        self.assertEqual(norm, "https://github.com/openai")

        for bad in ("javascript:alert(1)", "file:///C:/Windows/System32/cmd.exe", "data:text/html,hi", "vbscript:msgbox(1)", "about:blank"):
            with self.assertRaises(ValueError, msg=f"Expected browser validator to reject '{bad}'"):
                DesktopAgentPlugin.validate_and_normalize_web_url(bad)

    def test_intent_router_distinguishes_search_fetch_and_open(self) -> None:
        router = IntentRouter()
        r_search = router.route("Search the web for Python 3.13 release notes")
        self.assertIsNotNone(r_search)
        self.assertEqual(r_search.tool_name, "web_search")

        r_fetch = router.route("Read https://docs.python.org/3/")
        self.assertIsNotNone(r_fetch)
        self.assertEqual(r_fetch.tool_name, "fetch_webpage")

        r_open = router.route("Open https://github.com")
        self.assertIsNotNone(r_open)
        self.assertEqual(r_open.tool_name, "open_website")

    def test_live_network_web_search_if_reachable(self) -> None:
        """Attempts a real live HTTPS web_search query (honestly distinguishes live success vs offline)."""
        plugin = WebSearchAgentPlugin(enabled=True, timeout_seconds=8.0)
        try:
            res = plugin.tool_web_search({"query": "Python programming language", "max_results": 3})
            if not res.get("available"):
                # Honest offline behavior in restricted environments
                self.assertFalse(res.get("found"))
                self.assertTrue(bool(res.get("detail")))
            else:
                self.assertTrue(res.get("found"), f"Expected live results, got: {res}")
                self.assertGreater(len(res.get("results", [])), 0)
                first = res["results"][0]
                self.assertTrue(first["url"].startswith(("http://", "https://")))
                self.assertTrue(bool(first["title"]))
        finally:
            plugin.close()


class TestPhase5WebEndpoints(unittest.TestCase):
    """End-to-end tests against real local JarvisHTTPServer for continuous voice sessions & Origin checks."""

    def setUp(self) -> None:
        self.temp_dir, self.orch = _create_isolated_orchestrator()
        self.orch.voice.recording_sessions._is_stt_ready_fn = lambda: (True, "mock ready")
        self.orch.voice.recording_sessions._transcribe_fn = lambda _wav: "check my memory"
        self.server, self.port, _thread = run_server_in_background(self.orch, host="127.0.0.1", port=0)
        self.base_url = f"http://127.0.0.1:{self.port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.orch.shutdown()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _req(self, method: str, path: str, body: bytes = b"", headers: dict[str, str] | None = None) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body if method in ("POST", "PUT", "PATCH") else None,
            method=method,
            headers=headers or {},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_voice_session_http_lifecycle_and_origin_guard(self) -> None:
        # Cross-origin POST must be blocked with 403
        code_bad, data_bad = self._req(
            "POST",
            "/api/voice/session/start",
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(code_bad, 403)
        self.assertIn("cross-origin", data_bad.get("error", "").lower())

        # Start session
        code, start_data = self._req("POST", "/api/voice/session/start")
        self.assertEqual(code, 201)
        sid = start_data["session_id"]

        # Append segment 0
        wav = _make_pcm_wav(duration_s=0.35, amplitude=0.35)
        code, seg_data = self._req(
            "POST",
            f"/api/voice/session/{sid}/segment",
            body=wav,
            headers={"Content-Type": "audio/wav", "X-Segment-Index": "0"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(seg_data["segment_count"], 1)
        self.assertEqual(seg_data["partial_transcript"], "check my memory")

        # Pause & Resume
        code, p_data = self._req("POST", f"/api/voice/session/{sid}/pause")
        self.assertEqual(code, 200)
        self.assertEqual(p_data["state"], "paused")

        code, r_data = self._req("POST", f"/api/voice/session/{sid}/resume")
        self.assertEqual(code, 200)
        self.assertEqual(r_data["state"], "recording")

        # Finalize once succeeds, second time fails
        code, f_data = self._req("POST", f"/api/voice/session/{sid}/finalize")
        self.assertEqual(code, 200)
        self.assertTrue(f_data["ok"])
        self.assertEqual(f_data["text"], "check my memory")

        code2, f_data2 = self._req("POST", f"/api/voice/session/{sid}/finalize")
        self.assertEqual(code2, 400)
        self.assertFalse(f_data2["ok"])


if __name__ == "__main__":
    unittest.main()
