"""Regression tests for Spotify playback/skip fixes, zero-JSON streaming TTS, STT pickup, and real-time voice."""

from __future__ import annotations

import array
import io
import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from typing import Any, Iterator

JARVIS_ROOT = Path(__file__).resolve().parents[1]
if str(JARVIS_ROOT) not in sys.path:
    sys.path.insert(0, str(JARVIS_ROOT))

from agents.desktop.spotify_controller import (
    MediaSessionState,
    SpotifyController,
    SpotifyInstallInfo,
    _PS_GSMTC_ACTION_TEMPLATE,
    _PS_GSMTC_QUERY,
    _PS_SPOTIFY_CLICK_PLAY_TEMPLATE,
)
from ai.llm_client import BaseLLMProvider, ChatResponse, LocalModelInfo, StreamChunk
from core.intent_router import IntentRouter, IntentType
from core.orchestrator import JarvisOrchestrator
from voice.pipecat_pipeline import RealtimeVoiceTurnState
from voice.speech_to_text import clean_whisper_transcript, normalize_wav_pcm
from voice.streaming_tts import SentenceStreamBuffer
from voice.text_to_speech import strip_markdown_for_speech


class _ScriptedStreamLLM(BaseLLMProvider):
    provider_name = "mock-ollama"

    def __init__(self, responses: list[list[str]]) -> None:
        self._responses = list(responses)
        self._idx = 0

    def is_service_running(self) -> bool:
        return True

    def get_service_version(self) -> str | None:
        return "0.5.0-test"

    def list_models(self) -> list[LocalModelInfo]:
        return [LocalModelInfo(name="qwen2.5:3b", size_bytes=2_000_000_000)]

    def chat(self, model: str, messages: list[dict[str, str]], **kwargs: Any) -> ChatResponse:
        deltas = self._responses[min(self._idx, len(self._responses) - 1)]
        self._idx += 1
        return ChatResponse(content="".join(deltas), model=model, provider=self.provider_name)

    def chat_stream(
        self,
        model: str,
        messages: list[dict[str, str]],
        **kwargs: Any,
    ) -> Iterator[StreamChunk]:
        deltas = self._responses[min(self._idx, len(self._responses) - 1)]
        self._idx += 1
        for d in deltas:
            yield StreamChunk(delta=d, model=model, done=False)
        yield StreamChunk(delta="", model=model, done=True)


class _RetryableSpotifyController(SpotifyController):
    """Simulates Windows Spotify where GSMTC alone stays Paused until desktop shortcut triggers playback."""

    def __init__(self, *, shortcut_succeeds: bool = True, track_changes_on_shortcut: bool = True) -> None:
        super().__init__(platform_name="Windows", sleep_fn=lambda _s: None)
        self.shortcut_succeeds = shortcut_succeeds
        self.track_changes_on_shortcut = track_changes_on_shortcut
        self.running = True
        self.playing = False
        self.title = "Song A"
        self.artist = "Artist A"
        self.shortcut_calls: list[tuple[str, str | None]] = []
        self.uri_calls: list[str] = []

    def detect_installation(self) -> SpotifyInstallInfo:
        return SpotifyInstallInfo(installed=True, method="exe", executable_path=r"C:\Spotify\Spotify.exe")

    def is_spotify_running(self) -> bool:
        return self.running

    def launch_spotify(self, install: SpotifyInstallInfo) -> tuple[bool, str]:
        self.running = True
        return True, "Launched Spotify."

    def open_spotify_uri(self, uri: str) -> tuple[bool, str]:
        self.uri_calls.append(uri)
        return True, f"Opened {uri}"

    def query_media_session(self) -> MediaSessionState:
        return MediaSessionState(
            verified=True,
            session_found=True,
            is_spotify=True,
            source_app_id="Spotify.exe",
            playback_status="Playing" if self.playing else "Paused",
            title=self.title,
            artist=self.artist,
        )

    def send_media_session_command(self, action: str) -> tuple[bool, str]:
        # Simulate Windows GSMTC failing to start/skip so desktop shortcut retry is exercised
        return True, f"Sent '{action}' directly to Spotify media session."

    def click_spotify_play_button(
        self,
        query: str = "",
        uri_used: str | None = None,
        click_mode: str = "invoke",
    ) -> tuple[bool, str]:
        return False, "Mock UIA skipped."

    def trigger_spotify_desktop_shortcut(self, action: str, uri_used: str | None = None) -> tuple[bool, str]:
        self.shortcut_calls.append((action, uri_used))
        if action in ("play", "resume") and self.shortcut_succeeds:
            self.playing = True
            self.title = "Bohemian Rhapsody"
            self.artist = "Queen"
            return True, "Sent Spotify desktop shortcut for play."
        if action == "next" and self.track_changes_on_shortcut:
            self.playing = True
            self.title = "Starlight"
            self.artist = "Muse"
            return True, "Sent Spotify desktop shortcut for next."
        return True, f"Sent Spotify desktop shortcut for '{action}'."


class TestVoiceRealtimeAndSpotifyFixes(unittest.TestCase):
    def test_intent_router_music_next_previous_and_open_and_play(self) -> None:
        router = IntentRouter()

        for phrase in (
            "play the next music",
            "play next music",
            "play the next song",
            "next music",
            "skip this music",
            "skip to the next track on spotify",
        ):
            r = router.route(phrase)
            self.assertEqual(r.intent_type, IntentType.TOOL_REQUEST, phrase)
            self.assertEqual(r.tool_name, "spotify_control", phrase)
            self.assertEqual(r.tool_args.get("action"), "next", phrase)

        for phrase in ("play the previous music", "previous music", "play previous song"):
            r = router.route(phrase)
            self.assertEqual(r.tool_name, "spotify_control", phrase)
            self.assertEqual(r.tool_args.get("action"), "previous", phrase)

        r_open_play = router.route("open music and play this music")
        self.assertEqual(r_open_play.tool_name, "spotify_control")
        self.assertEqual(r_open_play.tool_args.get("action"), "play")

        r_open_song = router.route("open music and play Bohemian Rhapsody")
        self.assertEqual(r_open_song.tool_name, "spotify_control")
        self.assertEqual(r_open_song.tool_args.get("action"), "play_song")
        self.assertEqual(r_open_song.tool_args.get("query"), "Bohemian Rhapsody")

        r_open_pl = router.route("open spotify and play playlist Deep Focus")
        self.assertEqual(r_open_pl.tool_name, "spotify_control")
        self.assertEqual(r_open_pl.tool_args.get("action"), "play_playlist")
        self.assertEqual(r_open_pl.tool_args.get("query"), "Deep Focus")

    def test_spotify_gsmtc_strictly_targets_spotify_never_browser(self) -> None:
        self.assertNotIn("GetCurrentSession", _PS_GSMTC_QUERY)
        self.assertNotIn("GetCurrentSession", _PS_GSMTC_ACTION_TEMPLATE)

    def test_spotify_local_play_and_next_retry_and_verify_honestly(self) -> None:
        sp = _RetryableSpotifyController(shortcut_succeeds=True, track_changes_on_shortcut=True)
        res = sp.execute(action="play_song", query="Bohemian Rhapsody")
        self.assertTrue(res["playback_verified"])
        self.assertTrue(res["playback_started"])
        self.assertTrue(any(act == "play" for act, _ in sp.shortcut_calls))
        self.assertIn("Bohemian Rhapsody", res["detail"])
        self.assertNotIn("spotify:", res["detail"])
        self.assertNotIn("https://", res["detail"])

        # Next track should retry via Ctrl+Right shortcut and confirm new track
        next_res = sp.execute(action="next")
        self.assertTrue(next_res["playback_verified"])
        self.assertIn("Starlight", next_res["detail"])
        self.assertTrue(any(act == "next" for act, _ in sp.shortcut_calls))

        # If track does NOT change, Jarvis must NOT falsely claim it skipped
        sp_stuck = _RetryableSpotifyController(shortcut_succeeds=True, track_changes_on_shortcut=False)
        sp_stuck.playing = True
        stuck_res = sp_stuck.execute(action="next")
        self.assertFalse(stuck_res["playback_verified"])
        self.assertIn("could not switch", stuck_res["detail"].lower())

    def test_spotify_play_song_clicks_play_button_and_verifies_track_switch(self) -> None:
        # Verify Windows UI Automation PowerShell script uses DPI awareness, foreground focus, and UIA
        self.assertIn("UIAutomationClient", _PS_SPOTIFY_CLICK_PLAY_TEMPLATE)
        self.assertIn("SetProcessDPIAware", _PS_SPOTIFY_CLICK_PLAY_TEMPLATE)
        self.assertIn("SetForegroundWindow", _PS_SPOTIFY_CLICK_PLAY_TEMPLATE)
        self.assertIn("InvokePattern", _PS_SPOTIFY_CLICK_PLAY_TEMPLATE)

        class _UIAClickSpotifyController(_RetryableSpotifyController):
            def __init__(self, *, start_on_mode: str = "mouse", initially_playing: bool = False) -> None:
                super().__init__(shortcut_succeeds=False, track_changes_on_shortcut=False)
                self.start_on_mode = start_on_mode
                self.playing = initially_playing
                self.title = "Old Song" if initially_playing else ""
                self.artist = "Old Artist" if initially_playing else ""
                self.uia_calls: list[tuple[str, str | None, str]] = []

            def click_spotify_play_button(
                self,
                query: str = "",
                uri_used: str | None = None,
                click_mode: str = "invoke",
            ) -> tuple[bool, str]:
                self.uia_calls.append((query, uri_used, click_mode))
                if click_mode == self.start_on_mode:
                    self.playing = True
                    self.title = "Love Nwantiti (ah ah ah)"
                    self.artist = "CKay"
                    return True, f"Clicked Play ({click_mode})."
                if self.start_on_mode == "never":
                    return False, "No Play button found."
                return True, f"Invoked Play ({click_mode}) without playback yet."

        # Scenario 1: Spotify paused -> UIA invoke didn't start CEF playback -> automatic mouse click starts Love Nwantiti
        sp = _UIAClickSpotifyController(start_on_mode="mouse", initially_playing=False)
        res = sp.execute(action="play_song", query="love nawati")
        self.assertTrue(res["playback_verified"])
        self.assertTrue(res["playback_started"])
        self.assertIn("Love Nwantiti", res["detail"])
        self.assertEqual([m for _, _, m in sp.uia_calls], ["invoke", "mouse"])
        self.assertEqual(sp.uri_calls, ["spotify:search:love%20nawati"])

        # Scenario 2: Another song was ALREADY playing -> UIA mouse click switches to Love Nwantiti
        sp_switch = _UIAClickSpotifyController(start_on_mode="mouse", initially_playing=True)
        res_switch = sp_switch.execute(action="play_song", query="love nawati")
        self.assertTrue(res_switch["playback_verified"])
        self.assertIn("Love Nwantiti", res_switch["detail"])
        self.assertEqual([m for _, _, m in sp_switch.uia_calls], ["invoke", "mouse"])

        # Scenario 3: Another song was ALREADY playing and clicking Play failed -> MUST NOT pretend new song started
        sp_failed = _UIAClickSpotifyController(start_on_mode="never", initially_playing=True)
        res_failed = sp_failed.execute(action="play_song", query="love nawati")
        self.assertFalse(res_failed["playback_verified"])
        self.assertFalse(res_failed["playback_started"])
        self.assertIn("still playing Old Song", res_failed["detail"])

    def test_tts_never_speaks_json_tool_calls_or_spotify_uris(self) -> None:
        samples = [
            '```json\n{"tool": "spotify_control", "arguments": {"action": "play"}}\n```',
            '```json\n{"tool": "spotify_control"',
            '<tool_call>{"tool": "get_local_time", "arguments": {}}</tool_call>',
            "json",
            "Now playing Bohemian Rhapsody (verified playing).",
            "Opening https://open.spotify.com/playlist/37i9dQZF1F5p3rmiWPIYgZ now.",
        ]
        self.assertEqual(strip_markdown_for_speech(samples[0]), "")
        self.assertEqual(strip_markdown_for_speech(samples[1]), "")
        self.assertEqual(strip_markdown_for_speech(samples[2]), "")
        self.assertEqual(strip_markdown_for_speech(samples[3]), "")
        self.assertEqual(strip_markdown_for_speech(samples[4]), "Now playing Bohemian Rhapsody.")
        cleaned_url = strip_markdown_for_speech(samples[5])
        self.assertNotIn("http", cleaned_url)
        self.assertNotIn("37i9dQZF1F5p3rmiWPIYgZ", cleaned_url)

        # Streaming SentenceStreamBuffer split across backtick token boundaries must never leak 'json'
        buf = SentenceStreamBuffer()
        emitted: list[str] = []
        for delta in [
            "``",
            "`json\n",
            '{"tool": "spotify_control", ',
            '"arguments": {"action": "next"}}\n',
            "``",
            "`\n",
            "Skipped to Starlight.",
        ]:
            emitted.extend(buf.feed(delta))
        emitted.extend(buf.flush())
        joined = " ".join(emitted).lower()
        self.assertNotIn("json", joined)
        self.assertNotIn("tool", joined)
        self.assertIn("skipped to starlight", joined)

    def test_orchestrator_stream_suppresses_fenced_json_and_emits_live_tool_start(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            shutil.copytree(JARVIS_ROOT / "config", tmp_root / "config")
            llm = _ScriptedStreamLLM(
                [
                    # Step 1: Qwen accidentally emits a fenced ```json tool call instead of <tool_call>
                    ["``", "`json\n", '{"tool": "get_local_time", "arguments": {}}\n', "```"],
                    # Step 2: Clean short spoken reply
                    ["It is ", "currently ", "2:30 PM."],
                ]
            )
            orch = JarvisOrchestrator(
                project_root=tmp_root,
                llm_provider=llm,
            )
            orch.initialize()
            try:
                sess = orch.ensure_session()
                events = list(orch.handle_input_stream("Tell me something about time right now", session_id=sess.id))
                types = [e["type"] for e in events]
                self.assertIn("tool_start", types)
                self.assertIn("tool", types)
                self.assertLess(types.index("tool_start"), types.index("tool"))

                tool_start_evt = next(e for e in events if e["type"] == "tool_start")
                tool_done_evt = next(e for e in events if e["type"] == "tool")
                self.assertEqual(tool_start_evt["id"], tool_done_evt["id"])
                self.assertTrue(bool(tool_start_evt.get("label")))
                self.assertTrue(bool(tool_done_evt.get("summary")))

                streamed_text = "".join(e.get("delta", "") for e in events if e["type"] == "token")
                self.assertNotIn("json", streamed_text.lower())
                self.assertNotIn("get_local_time", streamed_text)
                self.assertIn("2:30 PM", streamed_text)
            finally:
                orch.shutdown()

    def test_stt_pcm_normalization_and_hallucination_cleanup(self) -> None:
        # Build a quiet 16-bit mono WAV (peak ~600 out of 32767) with a small DC offset
        raw_samples = array.array("h", [int(40 + 600 * (1 if (i // 16) % 2 == 0 else -1)) for i in range(1600)])
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(raw_samples.tobytes())
        quiet_wav = buf.getvalue()

        boosted_wav = normalize_wav_pcm(quiet_wav)
        with wave.open(io.BytesIO(boosted_wav), "rb") as wf:
            out_samples = array.array("h")
            out_samples.frombytes(wf.readframes(wf.getnframes()))
        self.assertGreater(max(abs(s) for s in out_samples), 3000)

        # Near-silence must NOT be amplified
        silent = array.array("h", [10 for _ in range(1600)])
        sbuf = io.BytesIO()
        with wave.open(sbuf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(silent.tobytes())
        self.assertEqual(normalize_wav_pcm(sbuf.getvalue()), sbuf.getvalue())

        # Hallucination artifact cleanup
        self.assertEqual(clean_whisper_transcript("[BLANK_AUDIO]"), "")
        self.assertEqual(clean_whisper_transcript("(upbeat music)"), "")
        self.assertEqual(clean_whisper_transcript("Thank you for watching."), "")
        self.assertEqual(clean_whisper_transcript("Play the next music [BLANK_AUDIO]"), "Play the next music")

    def test_realtime_voice_turn_state_barge_in(self) -> None:
        rt = RealtimeVoiceTurnState(allow_interruptions=True)
        self.assertEqual(rt.transition("listening"), "listening")
        self.assertFalse(rt.handle_user_speech_detected())
        self.assertEqual(rt.state, "user_speaking")
        rt.transition("speaking")
        self.assertTrue(rt.handle_user_speech_detected())
        self.assertEqual(rt.interruption_count, 1)
        self.assertEqual(rt.state, "user_speaking")

    def test_whisper_stt_model_switching_and_catalog(self) -> None:
        from voice.speech_to_text import WhisperCppSTT

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wdir = root / "data" / "models" / "whisper"
            wdir.mkdir(parents=True, exist_ok=True)
            (wdir / "ggml-base.en.bin").write_bytes(b"0" * 1024)
            (wdir / "ggml-tiny.en.bin").write_bytes(b"0" * 512)

            stt = WhisperCppSTT(
                {
                    "enabled": True,
                    "model_path": "data/models/whisper/ggml-base.en.bin",
                    "previous_model_path": "data/models/whisper/ggml-tiny.en.bin",
                },
                project_root=root,
            )
            models = stt.list_local_models()
            by_name = {m["filename"]: m for m in models}
            self.assertIn("ggml-base.en.bin", by_name)
            self.assertIn("ggml-tiny.en.bin", by_name)
            self.assertTrue(by_name["ggml-base.en.bin"]["installed"])
            self.assertTrue(by_name["ggml-base.en.bin"]["active"])

            # Switch to previous model (ggml-tiny.en.bin) -> previous becomes ggml-base.en.bin
            stt.set_model_path("data/models/whisper/ggml-tiny.en.bin")
            self.assertEqual(stt.model_path.name, "ggml-tiny.en.bin")
            self.assertEqual(stt.previous_model_path.name, "ggml-base.en.bin")

            # Toggle back to ggml-base.en.bin
            stt.set_model_path("data/models/whisper/ggml-base.en.bin")
            self.assertEqual(stt.model_path.name, "ggml-base.en.bin")
            self.assertEqual(stt.previous_model_path.name, "ggml-tiny.en.bin")

            # If configured ggml-base.en.bin is missing on disk, auto-fallback to installed ggml-tiny.en.bin
            (wdir / "ggml-base.en.bin").unlink()
            stt_fallback = WhisperCppSTT(
                {
                    "enabled": True,
                    "model_path": "data/models/whisper/ggml-base.en.bin",
                    "previous_model_path": "data/models/whisper/ggml-tiny.en.bin",
                },
                project_root=root,
            )
            self.assertIsNotNone(stt_fallback.model_path)
            self.assertEqual(stt_fallback.model_path.name, "ggml-tiny.en.bin")

    def test_piper1_gpl_synthesize_wav_and_noise_free_speech_filter(self) -> None:
        from unittest import mock
        from voice.text_to_speech import PiperTTS

        # Repeated json noise, emojis, raw paths, braces, and JSON KV fragments must never be spoken
        noisy = (
            'json, json, json {"tool": "spotify_control", "arguments": {"action": "next"}} '
            '🎵🔥 C:\\Users\\Test\\audio.wav === Now playing Starlight! 🚀'
        )
        clean = strip_markdown_for_speech(noisy)
        self.assertNotIn("json", clean.lower())
        self.assertNotIn("🎵", clean)
        self.assertNotIn("C:\\Users", clean)
        self.assertIn("Now playing Starlight", clean)
        self.assertEqual(strip_markdown_for_speech("json json json"), "")

        # Verify OHF-Voice/piper1-gpl synthesize_wav() path works in-memory without touching CLI --json-input
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model_file = root / "data" / "models" / "piper" / "voice.onnx"
            model_file.parent.mkdir(parents=True, exist_ok=True)
            model_file.write_bytes(b"fake-onnx")

            tts = PiperTTS(
                {"enabled": True, "voice_model_path": str(model_file)},
                project_root=root,
            )

            class _FakePiper1GplVoice:
                def __init__(self) -> None:
                    self.calls: list[str] = []

                def synthesize_wav(self, text: str, wav_file: wave.Wave_write, syn_config: Any = None) -> None:
                    self.calls.append(text)
                    wav_file.setnchannels(1)
                    wav_file.setsampwidth(2)
                    wav_file.setframerate(22050)
                    wav_file.writeframes(b"\x01\x02" * 200)

            fake_voice = _FakePiper1GplVoice()
            with (
                mock.patch.object(PiperTTS, "is_python_package_installed", return_value=True),
                mock.patch.object(PiperTTS, "find_cli_binary", return_value=Path("/usr/bin/piper")),
                mock.patch.object(tts, "_get_or_load_python_voice_locked", return_value=fake_voice),
            ):
                wav_bytes = tts.synthesize_to_bytes("Hello there! 🎵")
                self.assertGreater(len(wav_bytes), 44)
                self.assertEqual(fake_voice.calls, ["Hello there!"])

    def test_reference_repo_utility_tools_and_intent_routing(self) -> None:
        from agents.utilities.utility_tools import UtilitiesAgentPlugin, convert_unit_value, safe_eval_math

        # OpenJarvis AST calculator safety & accuracy
        self.assertAlmostEqual(safe_eval_math("245 * 2 + sqrt(144)"), 502.0)
        with self.assertRaises(ValueError):
            safe_eval_math("__import__('os').system('echo nope')")

        # Unit conversion
        miles, cat = convert_unit_value(100, "km", "miles")
        self.assertEqual(cat, "length")
        self.assertAlmostEqual(miles, 62.1371, places=3)
        deg_f, tcat = convert_unit_value(0, "C", "F")
        self.assertEqual(tcat, "temperature")
        self.assertAlmostEqual(deg_f, 32.0)

        # Notes persistence
        with tempfile.TemporaryDirectory() as tmp:
            plugin = UtilitiesAgentPlugin(project_root=Path(tmp))
            added = plugin._tool_manage_notes({"action": "add", "text": "Buy coffee"})
            self.assertEqual(added["count"], 1)
            listed = plugin._tool_manage_notes({"action": "list"})
            self.assertEqual(listed["count"], 1)
            deleted = plugin._tool_manage_notes({"action": "delete", "note_id": added["note"]["id"]})
            self.assertTrue(deleted["deleted"])

        # IntentRouter routes to OpenJarvis & Friday tools deterministically
        router = IntentRouter()
        self.assertEqual(router.route("calculate 15 * 4 + 2").tool_name, "calculator")
        self.assertEqual(router.route("what's the weather in Mumbai?").tool_name, "get_weather")
        self.assertEqual(router.route("give me the latest world news").tool_name, "get_world_news")
        self.assertEqual(router.route("open world monitor").tool_name, "open_world_monitor")
        self.assertEqual(router.route("convert 50 km to miles").tool_name, "convert_units")
        self.assertEqual(router.route("add a note: call dentist").tool_name, "manage_notes")
        self.assertEqual(router.route("read my clipboard").tool_name, "clipboard_tool")


if __name__ == "__main__":
    unittest.main()
