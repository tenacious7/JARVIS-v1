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


if __name__ == "__main__":
    unittest.main()
