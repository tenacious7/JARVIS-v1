"""Tests for Chrome profile discovery, screenshot-free CDP/Playwright DOM control, and existence checks."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from agents.web.chrome_dom_controller import (
    BrowserTabInfo,
    ChromeDOMController,
    _LocalCDPWebSocket,
    build_search_url,
    validate_browser_url,
)
from ai.llm_client import BaseLLMProvider, ChatResponse, LocalModelInfo, StreamChunk
from core.intent_router import IntentRouter, IntentType
from core.orchestrator import JarvisOrchestrator
from security.permission_manager import RiskLevel


class _StubLLMProvider(BaseLLMProvider):
    provider_name = "ollama"

    def is_service_running(self) -> bool:
        return True

    def get_service_version(self) -> str | None:
        return "0.5.7"

    def list_models(self) -> list[LocalModelInfo]:
        return [LocalModelInfo(name="qwen2.5:3b", size_bytes=1_950_000_000, family="qwen2")]

    def chat(self, model: str, messages: list[dict[str, Any]], options=None) -> ChatResponse:
        return ChatResponse(content="Stub chat reply.", model=model, provider=self.provider_name)

    def chat_stream(self, model: str, messages: list[dict[str, Any]], options=None, cancel_event=None):
        yield StreamChunk(delta="Stub chat reply.", done=True, model=model)


class FakeChromeDOMController(ChromeDOMController):
    """Deterministic in-memory CDP/Playwright simulator for unit testing without launching real Chrome."""

    def __init__(self, user_data_dir: Path, fail_cdp_eval: bool = False, fake_playwright: bool = False) -> None:
        super().__init__(
            cdp_port=9222,
            platform_name="Windows",
            user_data_dir=user_data_dir,
            chrome_executable=r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            sleep_fn=lambda _s: None,
        )
        self.launched_calls: list[dict[str, Any]] = []
        self.cdp_up = False
        self.fail_cdp_eval = fail_cdp_eval
        self.fake_playwright = fake_playwright
        self.playwright_calls = 0
        self.tabs: list[dict[str, Any]] = []
        self.tab_counter = 0
        self.page_state: dict[str, dict[str, Any]] = {}
        self.last_scroll: str = ""
        self.last_typed: dict[str, Any] = {}
        self.block_sensitive_next = False

    def _launch_chrome_process(self, chrome_exe: str, profile_dir: str | None, user_data_dir: Path | None = None) -> None:
        self.launched_calls.append(
            {"chrome_exe": chrome_exe, "profile_dir": profile_dir, "user_data_dir": str(user_data_dir or "")}
        )
        self.cdp_up = True
        if not self.tabs:
            self._add_tab("New Tab", "chrome://newtab/")

    def _add_tab(self, title: str, url: str) -> dict[str, Any]:
        self.tab_counter += 1
        tid = f"tab-{self.tab_counter}"
        ws_url = f"ws://127.0.0.1:9222/devtools/page/{tid}"
        tab = {
            "id": tid,
            "type": "page",
            "title": title,
            "url": url,
            "webSocketDebuggerUrl": ws_url,
        }
        self.tabs.append(tab)
        self._set_page_dom(tid, title, url)
        return tab

    def _set_page_dom(self, tid: str, title: str, url: str) -> None:
        if "duckduckgo.com" in url and "q=" in url:
            self.page_state[tid] = {
                "title": f"{title} - DuckDuckGo",
                "url": url,
                "headings": ["Search Results"],
                "text": "FastAPI modern web framework for building APIs with Python async support.\nUvicorn ASGI server.",
                "truncated": False,
                "scroll_y": 0,
                "scroll_height": 1800,
                "elements": [
                    {
                        "index": 1,
                        "tag": "a",
                        "type": "",
                        "text": "FastAPI Official Documentation",
                        "href": "https://fastapi.tiangolo.com/",
                    },
                    {
                        "index": 2,
                        "tag": "a",
                        "type": "",
                        "text": "FastAPI GitHub Repository",
                        "href": "https://github.com/fastapi/fastapi",
                    },
                ],
            }
        elif "fastapi.tiangolo.com" in url:
            self.page_state[tid] = {
                "title": "FastAPI Documentation",
                "url": url,
                "headings": ["FastAPI", "Async Support", "Features"],
                "text": "FastAPI is a modern, fast web framework.\nFull Python async and await support built on Starlette.\nAutomatic OpenAPI docs.",
                "truncated": False,
                "scroll_y": 0,
                "scroll_height": 2200,
                "elements": [
                    {"index": 1, "tag": "input", "type": "search", "text": "Search docs", "href": ""},
                    {"index": 2, "tag": "a", "type": "", "text": "Tutorial - User Guide", "href": "https://fastapi.tiangolo.com/tutorial/"},
                ],
            }
        else:
            self.page_state[tid] = {
                "title": title,
                "url": url,
                "headings": [title],
                "text": f"Page content for {title} ({url}).",
                "truncated": False,
                "scroll_y": 0,
                "scroll_height": 1000,
                "elements": [],
            }

    def _cdp_http_json(self, path: str, method: str = "GET", timeout: float = 3.0) -> Any:
        if not self.cdp_up:
            raise ConnectionRefusedError("CDP offline")
        if path == "/json/version":
            return {"Browser": "Chrome/136.0.0.0", "webSocketDebuggerUrl": "ws://127.0.0.1:9222/devtools/browser/1"}
        if path == "/json/list":
            return list(self.tabs)
        if path.startswith("/json/new"):
            url = "chrome://newtab/"
            if "?" in path:
                import urllib.parse
                url = urllib.parse.unquote(path.split("?", 1)[1]) or url
            title = "Search" if "duckduckgo" in url else url
            return self._add_tab(title, url)
        if path.startswith("/json/activate/"):
            return {"ok": True}
        if path.startswith("/json/close/"):
            tid = path.rsplit("/", 1)[-1]
            self.tabs = [t for t in self.tabs if t["id"] != tid]
            return {"closed": tid}
        return {}

    def _cdp_navigate_tab(self, ws_url: str, url: str, timeout: float = 8.0) -> None:
        tid = ws_url.rsplit("/", 1)[-1]
        for t in self.tabs:
            if t["id"] == tid:
                t["url"] = url
                t["title"] = "Search" if "duckduckgo" in url else url
        self._set_page_dom(tid, "Search" if "duckduckgo" in url else url, url)

    def _cdp_eval_on_tab(self, ws_url: str, expression: str, timeout: float = 8.0) -> Any:
        if self.fail_cdp_eval:
            raise RuntimeError("Simulated CDP websocket failure")
        return self._simulate_js(ws_url, expression)

    def is_playwright_installed(self) -> bool:  # type: ignore[override]
        return self.fake_playwright

    def _playwright_eval(self, expression: str, navigate_url: str | None = None) -> Any:
        self.playwright_calls += 1
        self.last_engine_used = "playwright_cdp"
        tid = self.active_tab_id or (self.tabs[-1]["id"] if self.tabs else "tab-1")
        ws_url = f"ws://127.0.0.1:9222/devtools/page/{tid}"
        if navigate_url:
            self._cdp_navigate_tab(ws_url, navigate_url)
        return self._simulate_js(ws_url, expression)

    def _simulate_js(self, ws_url: str, expression: str) -> Any:
        tid = ws_url.rsplit("/", 1)[-1]
        if expression.strip() == "document.readyState":
            return "complete"
        if "data-jarvis-idx" in expression and "elements.push" in expression:
            return dict(self.page_state.get(tid, {"title": "Empty", "url": "", "headings": [], "text": "", "elements": []}))
        if "clicked: true" in expression:
            # Parse requested click payload
            state = self.page_state.get(tid, {})
            elements = state.get("elements") or []
            target_el = elements[0] if elements else None
            if target_el and target_el.get("href"):
                new_url = target_el["href"]
                for t in self.tabs:
                    if t["id"] == tid:
                        t["url"] = new_url
                        t["title"] = "FastAPI Documentation"
                self._set_page_dom(tid, "FastAPI Documentation", new_url)
                return {"clicked": True, "label": target_el["text"], "tag": "a", "href": new_url}
            return {"clicked": False, "reason": "Element not found on current page."}
        if "blocked_sensitive" in expression:
            if self.block_sensitive_next and '"allow_sensitive": false' in expression:
                return {
                    "typed": False,
                    "blocked_sensitive": True,
                    "field_label": "password",
                    "reason": "Blocked typing into a sensitive password or payment field without explicit confirmation.",
                }
            self.last_typed = {"expr": expression}
            return {"typed": True, "submitted": '"submit": true' in expression, "field_label": "Search docs"}
        if "window.scroll" in expression:
            self.last_scroll = expression
            return {"scroll_y": 650}
        return {}


class TestChromeDOMBrowser(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="jarvis_chrome_dom_"))
        self.chrome_user_data = self._tmp / "ChromeUserData"
        self.chrome_user_data.mkdir(parents=True, exist_ok=True)
        local_state = {
            "profile": {
                "last_used": "Default",
                "info_cache": {
                    "Default": {
                        "name": "Personal",
                        "gaia_name": "Brijesh Personal",
                        "user_name": "personal@example.com",
                    },
                    "Profile 1": {
                        "name": "Work",
                        "gaia_name": "Brijesh Work",
                        "user_name": "work@company.com",
                    },
                    "System Profile": {
                        "name": "System",
                    },
                },
            }
        }
        (self.chrome_user_data / "Local State").write_text(json.dumps(local_state), encoding="utf-8")

        # Create isolated project root for orchestrator tests
        self.proj = self._tmp / "jarvis_proj"
        shutil.copytree(PROJECT_ROOT / "config", self.proj / "config")
        (self.proj / "data").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_profile_discovery_and_matching(self) -> None:
        ctrl = FakeChromeDOMController(user_data_dir=self.chrome_user_data)
        profiles = ctrl.discover_chrome_profiles()
        self.assertEqual(len(profiles), 2)
        self.assertEqual(profiles[0].display_name, "Personal")
        self.assertTrue(profiles[0].is_last_used)
        self.assertEqual(profiles[1].display_name, "Work")
        self.assertEqual(profiles[1].profile_dir, "Profile 1")

        # Match by number, display name, email, and folder
        self.assertEqual(ctrl.match_profile("2", profiles).profile_dir, "Profile 1")  # type: ignore[union-attr]
        self.assertEqual(ctrl.match_profile("work profile", profiles).profile_dir, "Profile 1")  # type: ignore[union-attr]
        self.assertEqual(ctrl.match_profile("personal@example.com", profiles).profile_dir, "Default")  # type: ignore[union-attr]
        self.assertEqual(ctrl.match_profile("Profile 1", profiles).display_name, "Work")  # type: ignore[union-attr]

    def test_security_url_validation_and_localhost_cdp_guard(self) -> None:
        ok, norm, _ = validate_browser_url("example.com/docs")
        self.assertTrue(ok)
        self.assertEqual(norm, "https://example.com/docs")

        for bad in ("file:///C:/Windows/win.ini", "javascript:alert(1)", "data:text/html,hi", "chrome://settings/passwords"):
            ok_bad, _, err = validate_browser_url(bad)
            self.assertFalse(ok_bad, f"Expected blocked URL: {bad}")
            self.assertTrue(bool(err))

        with self.assertRaises(PermissionError):
            _LocalCDPWebSocket("ws://evil.example.com:9222/devtools/page/1")

        # Lowest-latency default search engine uses DuckDuckGo Fast HTML
        fast_url, label = build_search_url("FastAPI async", engine="fast")
        self.assertIn("html.duckduckgo.com/html/?q=FastAPI+async", fast_url)
        self.assertIn("Fast HTML", label)

    def test_playwright_fallback_when_cdp_eval_fails(self) -> None:
        ctrl = FakeChromeDOMController(
            user_data_dir=self.chrome_user_data,
            fail_cdp_eval=True,
            fake_playwright=True,
        )
        ctrl.open_chrome(profile="Work")
        res = ctrl.read_page()
        self.assertTrue(res["ok"])
        self.assertEqual(res["dom_backend"], "playwright_cdp")
        self.assertGreaterEqual(ctrl.playwright_calls, 1)

    def test_sensitive_field_typing_blocked_and_high_risk_escalation(self) -> None:
        ctrl = FakeChromeDOMController(user_data_dir=self.chrome_user_data)
        ctrl.open_chrome(profile="Work")
        ctrl.block_sensitive_next = True
        blocked = ctrl.type_text("secret123", target="password", allow_sensitive=False)
        self.assertFalse(blocked["ok"])
        self.assertTrue(blocked.get("blocked_sensitive"))

        orch = JarvisOrchestrator(
            project_root=self.proj,
            llm_provider=_StubLLMProvider(),
            chrome_controller=ctrl,
        )
        orch.initialize()
        try:
            self.assertEqual(orch.permissions.get_risk_level("browser_type", {"text": "hi"}), RiskLevel.MEDIUM)
            self.assertEqual(
                orch.permissions.get_risk_level("browser_type", {"text": "pw", "allow_sensitive": True}),
                RiskLevel.HIGH,
            )
        finally:
            orch.shutdown()

    def test_existence_queries_route_to_web_search_without_hijacking_local_files(self) -> None:
        router = IntentRouter()
        r1 = router.route("Does Python 3.13 exist?")
        self.assertEqual(r1.intent_type, IntentType.TOOL_REQUEST)
        self.assertEqual(r1.tool_name, "web_search")

        r2 = router.route("check if DuckDB exists")
        self.assertEqual(r2.intent_type, IntentType.TOOL_REQUEST)
        self.assertEqual(r2.tool_name, "web_search")

        r3 = router.route("does async exist on this page?")
        self.assertEqual(r3.intent_type, IntentType.TOOL_REQUEST)
        self.assertEqual(r3.tool_name, "browser_read_page")
        self.assertEqual(r3.tool_args.get("check_term"), "async")

        r4 = router.route("does this file exist?")
        self.assertNotEqual(r4.tool_name, "web_search")

    def test_full_multiturn_chrome_profile_and_dom_control_flow(self) -> None:
        ctrl = FakeChromeDOMController(user_data_dir=self.chrome_user_data)
        orch = JarvisOrchestrator(
            project_root=self.proj,
            llm_provider=_StubLLMProvider(),
            chrome_controller=ctrl,
        )
        orch.initialize()
        try:
            # 1. "open chrome" ALWAYS asks which profile first (before confirmation)
            t1 = orch.handle_input("open chrome")
            self.assertIsNone(t1.pending_confirmation)
            self.assertIn("Which Chrome profile would you like to open?", t1.response_text)
            self.assertIn("Personal", t1.response_text)
            self.assertIn("Work", t1.response_text)

            # 2. User picks "Work" -> triggers Low-risk confirmation -> user confirms "yes"
            t2 = orch.handle_input("Work")
            self.assertIsNotNone(t2.pending_confirmation)
            self.assertEqual(t2.pending_confirmation.tool_name, "browser_open_chrome")  # type: ignore[union-attr]
            self.assertEqual(t2.pending_confirmation.arguments.get("profile"), "Profile 1")  # type: ignore[union-attr]

            t3 = orch.handle_input("yes")
            self.assertIn("Opened Chrome with the Work", t3.response_text)
            self.assertIn("What would you like me to do?", t3.response_text)
            self.assertEqual(ctrl.launched_calls[-1]["profile_dir"], "Profile 1")

            # 3. "open a new tab and search for FastAPI" -> confirm -> searches via fastest engine & lists links
            t4 = orch.handle_input("open a new tab and search for FastAPI")
            self.assertIsNotNone(t4.pending_confirmation)
            self.assertEqual(t4.pending_confirmation.tool_name, "browser_search")  # type: ignore[union-attr]
            self.assertTrue(t4.pending_confirmation.arguments.get("new_tab"))  # type: ignore[union-attr]

            t5 = orch.handle_input("yes")
            self.assertIn("FastAPI Official Documentation", t5.response_text)
            self.assertIn("DuckDuckGo Fast HTML", t5.response_text)

            # 4. "click the first link" -> confirm -> clicks DOM element & navigates to FastAPI docs
            t6 = orch.handle_input("click the first link")
            self.assertIsNotNone(t6.pending_confirmation)
            self.assertEqual(t6.pending_confirmation.tool_name, "browser_click")  # type: ignore[union-attr]

            t7 = orch.handle_input("yes")
            self.assertIn("FastAPI Official Documentation", t7.response_text)
            self.assertIn("FastAPI Documentation", t7.response_text)

            # 5. "does async exist on this page?" -> read-only live DOM check (no confirmation needed!)
            t8 = orch.handle_input("does async exist on this page?")
            self.assertIsNone(t8.pending_confirmation)
            self.assertEqual(t8.used_tool, "browser_read_page")
            self.assertIn("Yes, **async** appears on **FastAPI Documentation**", t8.response_text)

            # 6. "scroll down" -> confirms on first use, then "scroll up" runs automatically via remembered scope
            t9 = orch.handle_input("scroll down")
            self.assertIsNotNone(t9.pending_confirmation)
            self.assertEqual(t9.pending_confirmation.tool_name, "browser_scroll")  # type: ignore[union-attr]
            t9_yes = orch.handle_input("yes")
            self.assertIn("Scrolled down", t9_yes.response_text)
            t9_repeat = orch.handle_input("scroll up")
            self.assertIsNone(t9_repeat.pending_confirmation)
            self.assertEqual(t9_repeat.used_tool, "browser_scroll")
            self.assertIn("Scrolled up", t9_repeat.response_text)

            # 7. "list tabs" -> read-only, shows open tabs
            t10 = orch.handle_input("list tabs")
            self.assertEqual(t10.used_tool, "browser_list_tabs")
            self.assertIn("FastAPI Documentation", t10.response_text)

            # 8. "type uvicorn into search and submit" -> Medium risk confirmation -> executes
            t11 = orch.handle_input("type uvicorn into search and submit")
            self.assertIsNotNone(t11.pending_confirmation)
            self.assertEqual(t11.pending_confirmation.tool_name, "browser_type")  # type: ignore[union-attr]
            t12 = orch.handle_input("yes")
            self.assertIn("Typed into 'Search docs' and submitted.", t12.response_text)
        finally:
            orch.shutdown()

    def test_open_chrome_with_deferred_search_asks_profile_then_searches(self) -> None:
        ctrl = FakeChromeDOMController(user_data_dir=self.chrome_user_data)
        orch = JarvisOrchestrator(
            project_root=self.proj,
            llm_provider=_StubLLMProvider(),
            chrome_controller=ctrl,
        )
        orch.initialize()
        try:
            # Pre-approve browser_open_chrome so picking profile executes immediately
            orch.permissions.remember_approval("browser_open_chrome", {})

            t1 = orch.handle_input("open chrome and search for FastAPI")
            self.assertIn("Which Chrome profile would you like to open?", t1.response_text)

            t2 = orch.handle_input("1")
            self.assertEqual(ctrl.launched_calls[-1]["profile_dir"], "Default")
            self.assertIn("FastAPI", t2.response_text)
            self.assertIn("FastAPI Official Documentation", t2.response_text)
        finally:
            orch.shutdown()


if __name__ == "__main__":
    unittest.main()
