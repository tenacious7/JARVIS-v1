"""Tests for ChatGPT/Gemini control, multi-app DOM adapters, witty JARVIS persona, and low-latency RAG/CDP."""

from __future__ import annotations

import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

JARVIS_ROOT = Path(__file__).resolve().parents[1]
if str(JARVIS_ROOT) not in sys.path:
    sys.path.insert(0, str(JARVIS_ROOT))

from agents.web.chrome_dom_controller import BrowserTabInfo, ChromeDOMController, rank_relevant_chunks
from agents.web.search_tools import WebSearchAgentPlugin
from agents.web.web_app_controller import WebAppDOMController
from ai.prompts import build_system_prompt, select_relevant_tool_schemas
from core.intent_router import IntentRouter, IntentType
from core.jarvis_persona import witty_cancel_reply, witty_confirm_prompt
from core.orchestrator import JarvisOrchestrator
from security.permission_manager import RiskLevel


class _DummyLLM:
    provider_name = "ollama"

    def __init__(self, reply: str = "Done.") -> None:
        self.reply = reply
        self.calls: list[list[dict[str, str]]] = []

    def is_service_running(self) -> bool:
        return True

    def get_service_version(self) -> str | None:
        return "0.5.7"

    def list_models(self) -> list[Any]:
        from ai.llm_client import LocalModelInfo
        return [LocalModelInfo(name="qwen2.5:7b", size_bytes=4_000_000_000, family="qwen2")]

    def chat(self, model: str = "", messages: list[dict[str, str]] | None = None, **_kwargs: Any) -> Any:
        from ai.llm_client import ChatResponse
        self.calls.append(messages or [])
        return ChatResponse(content=self.reply, model=model or "qwen2.5:7b", provider="ollama")

    def chat_stream(self, model: str = "", messages: list[dict[str, str]] | None = None, **_kwargs: Any):
        from ai.llm_client import StreamChunk
        self.calls.append(messages or [])
        yield StreamChunk(delta=self.reply, done=True, model=model or "qwen2.5:7b")


def _make_orchestrator() -> tuple[Path, JarvisOrchestrator]:
    temp_dir = Path(tempfile.mkdtemp(prefix="jarvis_apps_test_"))
    shutil.copytree(JARVIS_ROOT / "config", temp_dir / "config")
    shutil.copytree(JARVIS_ROOT / "web", temp_dir / "web")
    orch = JarvisOrchestrator(
        project_root=temp_dir,
        llm_provider=_DummyLLM(),
    )
    orch.initialize()
    return temp_dir, orch


class TestIntentRouterAppsAndWindows(unittest.TestCase):
    """Verify deterministic routing for ChatGPT, Gemini, YouTube, Gmail, Drive, WhatsApp, Discord, and Windows."""

    def setUp(self) -> None:
        self.router = IntentRouter()

    def test_chatgpt_and_gemini_routes_and_context_followups(self) -> None:
        r1 = self.router.route("Open a new chat in ChatGPT")
        self.assertEqual(r1.tool_name, "ai_chat_control")
        self.assertEqual(r1.tool_args, {"app": "chatgpt", "action": "new_chat"})

        r2 = self.router.route("Open my python debugging chat in ChatGPT")
        self.assertEqual(r2.tool_name, "ai_chat_control")
        self.assertEqual(r2.tool_args, {"app": "chatgpt", "action": "open_chat", "chat_name": "python debugging"})

        r3 = self.router.route("Open the resume chat in Gemini")
        self.assertEqual(r3.tool_name, "ai_chat_control")
        self.assertEqual(r3.tool_args, {"app": "gemini", "action": "open_chat", "chat_name": "resume"})

        r4 = self.router.route("List my ChatGPT chats")
        self.assertEqual(r4.tool_name, "ai_chat_control")
        self.assertEqual(r4.tool_args, {"app": "chatgpt", "action": "list_chats"})

        r5 = self.router.route("Ask Gemini to explain quantum tunneling")
        self.assertEqual(r5.tool_name, "ai_chat_control")
        self.assertEqual(r5.tool_args, {"app": "gemini", "action": "send_prompt", "prompt": "explain quantum tunneling"})

        r6 = self.router.route("What did ChatGPT say?")
        self.assertEqual(r6.tool_name, "ai_chat_control")
        self.assertEqual(r6.tool_args, {"app": "chatgpt", "action": "read_reply"})

        # Active web app follow-up without naming the app again
        r7 = self.router.route("new chat", discussed_entities={"active_web_app": "gemini"})
        self.assertEqual(r7.tool_name, "ai_chat_control")
        self.assertEqual(r7.tool_args, {"app": "gemini", "action": "new_chat"})

        # Desktop app fallback when user explicitly says desktop
        r8 = self.router.route("Open a new chat in ChatGPT desktop")
        self.assertEqual(r8.tool_name, "desktop_window_control")
        self.assertEqual(r8.tool_args, {"action": "shortcut", "app_name": "chatgpt", "shortcut": "new_chat"})

    def test_youtube_gmail_drive_whatsapp_discord_and_desktop_windows(self) -> None:
        r_yt_s = self.router.route("Search YouTube for lo-fi coding beats")
        self.assertEqual(r_yt_s.tool_name, "web_app_control")
        self.assertEqual(r_yt_s.tool_args, {"app": "youtube", "action": "search", "query": "lo-fi coding beats"})

        r_yt_p = self.router.route("Pause YouTube")
        self.assertEqual(r_yt_p.tool_name, "web_app_control")
        self.assertEqual(r_yt_p.tool_args, {"app": "youtube", "action": "pause"})

        r_yt_v = self.router.route("Play the first YouTube video")
        self.assertEqual(r_yt_v.tool_name, "web_app_control")
        self.assertEqual(r_yt_v.tool_args, {"app": "youtube", "action": "open_video", "target": "1"})

        r_gm = self.router.route("Search Gmail for flight confirmation")
        self.assertEqual(r_gm.tool_name, "web_app_control")
        self.assertEqual(r_gm.tool_args, {"app": "gmail", "action": "search", "query": "flight confirmation"})

        r_dr = self.router.route("Find Q4 roadmap in Google Drive")
        self.assertEqual(r_dr.tool_name, "web_app_control")
        self.assertEqual(r_dr.tool_args, {"app": "drive", "action": "search", "query": "Q4 roadmap"})

        r_wa_open = self.router.route("Open WhatsApp chat with Alex")
        self.assertEqual(r_wa_open.tool_name, "web_app_control")
        self.assertEqual(r_wa_open.tool_args, {"app": "whatsapp", "action": "open_chat", "target": "Alex"})

        r_wa_send = self.router.route("Send Running 5 minutes late to Alex on WhatsApp")
        self.assertEqual(r_wa_send.tool_name, "web_app_control")
        self.assertEqual(
            r_wa_send.tool_args,
            {"app": "whatsapp", "action": "send_message", "target": "Alex", "message": "Running 5 minutes late"},
        )

        r_dc_read = self.router.route("Read Discord messages")
        self.assertEqual(r_dc_read.tool_name, "web_app_control")
        self.assertEqual(r_dc_read.tool_args, {"app": "discord", "action": "read"})

        r_win_list = self.router.route("List open windows")
        self.assertEqual(r_win_list.tool_name, "desktop_window_control")
        self.assertEqual(r_win_list.tool_args, {"action": "list"})

        r_win_focus = self.router.route("Switch to VS Code")
        self.assertEqual(r_win_focus.tool_name, "desktop_window_control")
        self.assertEqual(r_win_focus.tool_args, {"action": "focus", "app_name": "vs code"})

        # Ensure Chrome tab switching is never hijacked by desktop window switching
        r_tab = self.router.route("Switch to tab 2")
        self.assertEqual(r_tab.tool_name, "browser_switch_tab")


class TestWebAppDOMControllerAndPermissions(unittest.TestCase):
    """Verify ChatGPT/Gemini sidebar chat matching, YouTube/Gmail/WhatsApp DOM adapters, and risk tiers."""

    def test_chatgpt_list_open_by_fuzzy_name_and_new_chat(self) -> None:
        chrome = ChromeDOMController()
        controller = WebAppDOMController(chrome)
        fake_tab = BrowserTabInfo(
            tab_id="tab-gpt",
            title="ChatGPT",
            url="https://chatgpt.com/",
            ws_url="ws://127.0.0.1:9222/devtools/page/tab-gpt",
            active=True,
        )

        def fake_eval(_tab: BrowserTabInfo, expr: str, navigate_url: str | None = None) -> Any:
            if "qWords" in expr:
                return {"ok": True, "title": "Python Debugging Notes", "href": "/c/111"}
            if 'href*="/c/"' in expr:
                return {
                    "ok": True,
                    "chats": [
                        {"index": 1, "title": "Python Debugging Notes", "href": "/c/111"},
                        {"index": 2, "title": "Resume Review Draft", "href": "/c/222"},
                    ],
                }
            if "New chat" in expr:
                return {"ok": True, "label": "New chat"}
            if "data-message-author-role" in expr:
                return {"ok": True, "reply": "Use pytest -k for faster targeted runs."}
            return {"ok": True}

        with (
            mock.patch.object(chrome, "open_or_focus_site", return_value=(fake_tab, False)),
            mock.patch.object(chrome, "_eval_with_fallback", side_effect=fake_eval),
        ):
            listed = controller.ai_chat("chatgpt", "list_chats")
            self.assertTrue(listed["ok"])
            self.assertEqual(len(listed["chats"]), 2)

            opened = controller.ai_chat("chatgpt", "open_chat", chat_name="python debugging")
            self.assertTrue(opened["ok"])
            self.assertEqual(opened["chat_title"], "Python Debugging Notes")
            self.assertIn("Python Debugging Notes", opened["detail"])

            new_res = controller.ai_chat("chatgpt", "new_chat")
            self.assertTrue(new_res["ok"])
            self.assertIn("ChatGPT", new_res["detail"])

            reply_res = controller.ai_chat("chatgpt", "read_reply")
            self.assertTrue(reply_res["ok"])
            self.assertIn("pytest -k", reply_res["reply"])

    def test_dynamic_risk_tiers_and_witty_orchestrator_flow(self) -> None:
        temp_dir, orch = _make_orchestrator()
        try:
            # Read-only actions bypass confirmation immediately
            self.assertEqual(
                orch.permissions.get_risk_level("ai_chat_control", {"app": "chatgpt", "action": "list_chats"}),
                RiskLevel.READ_ONLY,
            )
            self.assertEqual(
                orch.permissions.get_risk_level("ai_chat_control", {"app": "gemini", "action": "read_reply"}),
                RiskLevel.READ_ONLY,
            )
            self.assertEqual(
                orch.permissions.get_risk_level("web_app_control", {"app": "gmail", "action": "read"}),
                RiskLevel.READ_ONLY,
            )
            self.assertEqual(
                orch.permissions.get_risk_level("desktop_window_control", {"action": "list"}),
                RiskLevel.READ_ONLY,
            )

            # Sending prompts/messages are Medium risk (require explicit confirmation)
            self.assertEqual(
                orch.permissions.get_risk_level("ai_chat_control", {"app": "chatgpt", "action": "send_prompt"}),
                RiskLevel.MEDIUM,
            )
            self.assertEqual(
                orch.permissions.get_risk_level("web_app_control", {"app": "whatsapp", "action": "send_message"}),
                RiskLevel.MEDIUM,
            )

            # End-to-end confirm + execute + witty response + active_web_app persistence
            with mock.patch.object(
                orch.mcp.browser_plugin.web_apps,
                "ai_chat",
                return_value={
                    "source_type": "local_browser",
                    "ok": True,
                    "app": "chatgpt",
                    "action": "new_chat",
                    "url": "https://chatgpt.com/",
                    "detail": "Fresh ChatGPT chat is ready. Try not to replace me.",
                },
            ):
                sess = orch.ensure_session()
                turn1 = orch.handle_input("Open a new chat in ChatGPT", session_id=sess.id)
                self.assertIsNotNone(turn1.pending_confirmation)
                # Witty crisp confirmation prompt (no robotic "Should I proceed?")
                self.assertNotIn("Should I proceed?", turn1.response_text)
                self.assertLess(len(turn1.response_text.split()), 22)

                turn2 = orch.handle_input("yes", session_id=sess.id)
                self.assertIn("Fresh ChatGPT chat is ready", turn2.response_text)

                ctx = orch.memory.get_task_context(sess.id)
                self.assertEqual(ctx.discussed_entities.get("active_web_app"), "chatgpt")

            # Cancellation also returns witty non-robotic micro-reply
            turn3 = orch.handle_input("Send Hello to Alex on WhatsApp", session_id=sess.id)
            self.assertIsNotNone(turn3.pending_confirmation)
            turn4 = orch.handle_input("cancel", session_id=sess.id)
            self.assertIn("cancelled", turn4.response_text.lower())
        finally:
            orch.shutdown()
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_witty_persona_varies_and_stays_short(self) -> None:
        prompts = {witty_confirm_prompt("Open YouTube") for _ in range(3)}
        self.assertGreaterEqual(len(prompts), 2)
        for p in prompts:
            self.assertLess(len(p.split()), 16)

        cancels = {witty_cancel_reply("Open YouTube") for _ in range(3)}
        self.assertGreaterEqual(len(cancels), 2)


class TestAggressiveLowLatencyOptimizations(unittest.TestCase):
    """Verify persistent CDP WS pooling, DOM snapshot caching, concurrent web search racing, RAG ranking & slim prompts."""

    def test_persistent_cdp_ws_pool_reuses_socket_and_snapshot_cache_invalidates(self) -> None:
        ctrl = ChromeDOMController()
        connect_count = 0

        class _FakeWS:
            def __init__(self, _ws_url: str, timeout: float = 4.0) -> None:
                nonlocal connect_count
                connect_count += 1
                self.is_connected = False
                self.calls = 0

            def connect(self) -> None:
                self.is_connected = True

            def call(self, method: str, _params: dict[str, Any] | None = None) -> dict[str, Any]:
                self.calls += 1
                if method == "Runtime.evaluate":
                    return {
                        "result": {
                            "value": {
                                "title": "Fast Page",
                                "url": "https://example.com/fast",
                                "headings": ["Overview"],
                                "text": "Paragraph about Python async.\n\nParagraph about Rust ownership.",
                                "links": [{"index": 1, "text": "Docs", "href": "https://example.com/docs"}],
                            }
                        }
                    }
                return {}

            def close(self) -> None:
                self.is_connected = False

        tab = BrowserTabInfo(
            tab_id="tab-pool-1",
            title="Fast Page",
            url="https://example.com/fast",
            ws_url="ws://127.0.0.1:9222/devtools/page/tab-pool-1",
            active=True,
        )

        with (
            mock.patch("agents.web.chrome_dom_controller._LocalCDPWebSocket", _FakeWS),
            mock.patch.object(ctrl, "is_cdp_available", return_value=True),
            mock.patch.object(ctrl, "get_tabs", return_value=[tab]),
        ):
            r1 = ctrl.read_page(question="Tell me about Rust ownership")
            self.assertTrue(r1["ok"])
            self.assertFalse(r1.get("cached"))
            self.assertIn("Rust ownership", r1.get("focused_excerpt", ""))
            self.assertEqual(connect_count, 1)

            # Second read hits 10s snapshot cache without any new WS call or reconnect
            r2 = ctrl.read_page(question="Tell me about Python async")
            self.assertTrue(r2["ok"])
            self.assertTrue(r2.get("cached"))
            self.assertIn("Python async", r2.get("focused_excerpt", ""))
            self.assertEqual(connect_count, 1)

            # Invalidate cache and call again -> reuses SAME pooled socket (still connect_count == 1)
            ctrl.invalidate_snapshot_cache("tab-pool-1")
            r3 = ctrl.read_page()
            self.assertTrue(r3["ok"])
            self.assertFalse(r3.get("cached"))
            self.assertEqual(connect_count, 1)

        ctrl.close()

    def test_concurrent_search_racing_returns_fast_provider_and_caches(self) -> None:
        plugin = WebSearchAgentPlugin(enabled=True, timeout_seconds=2.5)
        call_counts = {"ddg": 0, "wiki": 0}

        def slow_ddg(_q: str, _n: int) -> tuple[list[dict[str, str]], str | None]:
            call_counts["ddg"] += 1
            time.sleep(0.45)
            return ([{"title": "Slow DDG", "url": "https://ddg.example", "snippet": "slow", "source": "ddg"}], None)

        def slow_lite(_q: str, _n: int) -> tuple[list[dict[str, str]], str | None]:
            time.sleep(0.45)
            return ([], None)

        def fast_wiki(_q: str, _n: int) -> tuple[list[dict[str, str]], str | None]:
            call_counts["wiki"] += 1
            time.sleep(0.02)
            return ([{"title": "Fast Wiki", "url": "https://en.wikipedia.org/wiki/Fast", "snippet": "instant", "source": "en.wikipedia.org"}], None)

        try:
            with (
                mock.patch.object(plugin, "_search_duckduckgo_html", side_effect=slow_ddg),
                mock.patch.object(plugin, "_search_duckduckgo_lite", side_effect=slow_lite),
                mock.patch.object(plugin, "_search_wikipedia", side_effect=fast_wiki),
            ):
                t0 = time.monotonic()
                res1 = plugin.tool_web_search({"query": "concurrent speed test", "max_results": 3})
                elapsed = time.monotonic() - t0

                self.assertTrue(res1["available"])
                self.assertEqual(res1["provider"], "wikipedia")
                self.assertEqual(res1["results"][0]["title"], "Fast Wiki")
                self.assertLess(elapsed, 0.30, f"Race should return before slow 0.45s provider finishes (took {elapsed:.3f}s)")

                # Second identical query hits 120s TTL cache immediately
                res2 = plugin.tool_web_search({"query": "concurrent speed test", "max_results": 3})
                self.assertTrue(res2.get("cached"))
                self.assertEqual(call_counts["wiki"], 1)
        finally:
            plugin.close()

    def test_rank_relevant_chunks_and_fetch_webpage_rag_cache(self) -> None:
        long_doc = (
            "Welcome to our generic site navigation menu, sidebar widgets, and cookie policy banner.\n\n"
            "PostgreSQL 17 introduces improved vacuum memory management and streaming I/O for sequential scans.\n\n"
            "Footer copyright notice and unrelated marketing newsletter signup links at the very bottom."
        )
        ranked = rank_relevant_chunks(long_doc, "PostgreSQL 17 streaming I/O", max_chars=120)
        self.assertIn("streaming I/O", ranked)
        self.assertNotIn("copyright notice", ranked)

        plugin = WebSearchAgentPlugin(enabled=True)
        http_calls = 0

        def fake_http(_method: str, _url: str, **_kwargs: Any) -> tuple[int, dict[str, str], bytes]:
            nonlocal http_calls
            http_calls += 1
            html = (
                "<html><head><title>PG17 Notes</title></head><body>"
                "<p>Generic header menu items.</p>"
                "<p>PostgreSQL 17 adds faster vacuum memory and streaming I/O.</p>"
                "<p>Unrelated footer text.</p>"
                "</body></html>"
            ).encode("utf-8")
            return 200, {"content-type": "text/html"}, html

        try:
            with (
                mock.patch("agents.web.search_tools.validate_public_http_url", return_value=(True, "https://pg.example/17", "")),
                mock.patch.object(plugin, "_http_request", side_effect=fake_http),
            ):
                p1 = plugin.tool_fetch_webpage({"url": "https://pg.example/17", "question": "streaming I/O"})
                self.assertTrue(p1["fetched"])
                self.assertFalse(p1.get("cached", False))
                self.assertIn("streaming I/O", p1["content"])

                p2 = plugin.tool_fetch_webpage({"url": "https://pg.example/17", "question": "streaming I/O"})
                self.assertTrue(p2["cached"])
                self.assertEqual(http_calls, 1)
        finally:
            plugin.close()

    def test_dynamic_slim_tool_prompt_slashes_token_size(self) -> None:
        temp_dir, orch = _make_orchestrator()
        try:
            all_schemas = orch.mcp.discover_tools()
            self.assertGreaterEqual(len(all_schemas), 45)

            slim = select_relevant_tool_schemas(all_schemas, user_text="How much RAM is free right now?", max_tools=12)
            self.assertLessEqual(len(slim), 12)
            slim_names = {s["name"] for s in slim}
            self.assertIn("get_memory_usage", slim_names)
            self.assertNotIn("spotify_control", slim_names)

            full_prompt = build_system_prompt(available_tool_schemas=all_schemas, user_text="")
            slim_prompt = build_system_prompt(
                available_tool_schemas=all_schemas,
                user_text="How much RAM is free right now?",
            )
            self.assertLess(len(slim_prompt), len(full_prompt) * 0.45)
        finally:
            orch.shutdown()
            shutil.rmtree(temp_dir, ignore_errors=True)


class TestAsciiDrawTool(unittest.TestCase):
    """Verify Nokse22/ascii-draw adapted diagrams, tables, trees, flowcharts, banners, and routing."""

    def test_ascii_draw_modes_and_intent_routing(self) -> None:
        from agents.utilities.ascii_draw_tool import run_ascii_draw

        box = run_ascii_draw({"mode": "box", "text": "Hello", "style": "double"})
        self.assertIn("╔", box["ascii_art"])
        self.assertIn("Hello", box["ascii_art"])

        table = run_ascii_draw(
            {"mode": "table", "rows": [["App", "Mode"], ["ChatGPT", "CDP"], ["Spotify", "API"]], "style": "light"}
        )
        self.assertIn("┌", table["ascii_art"])
        self.assertIn("ChatGPT", table["ascii_art"])

        tree = run_ascii_draw({"mode": "tree", "text": "JARVIS\n  core\n    orchestrator.py\n  agents", "style": "light"})
        self.assertIn("├──", tree["ascii_art"])
        self.assertIn("└──", tree["ascii_art"])

        flow = run_ascii_draw({"mode": "flow", "nodes": ["Mic", "STT", "JARVIS", "TTS"], "style": "rounded"})
        self.assertIn("╭", flow["ascii_art"])
        self.assertIn("Mic", flow["ascii_art"])

        banner = run_ascii_draw({"mode": "banner", "text": "AI"})
        self.assertIn("██", banner["ascii_art"])

        router = IntentRouter()
        routed = router.route("Draw a flowchart Voice -> LLM -> Tools")
        self.assertEqual(routed.tool_name, "ascii_draw")
        self.assertEqual(routed.tool_args["mode"], "flow")

        temp_dir, orch = _make_orchestrator()
        try:
            turn = orch.handle_input("Draw an ascii box JARVIS Ready")
            self.assertIn("JARVIS Ready", turn.response_text)
            self.assertIn("```", turn.response_text)
        finally:
            orch.shutdown()
            shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
