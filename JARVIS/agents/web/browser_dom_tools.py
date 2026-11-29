"""MCP tool plugin exposing screenshot-free Chrome profile selection and live DOM control."""

from __future__ import annotations

from typing import Any

from agents import BaseAgentPlugin
from agents.web.chrome_dom_controller import ChromeDOMController
from agents.web.web_app_controller import WebAppDOMController
from mcp.tool_registry import ToolDefinition
from security.permission_manager import PermissionTier


class BrowserDOMAgentPlugin(BaseAgentPlugin):
    """Provides Chrome profile selection, tab control, AI chat/web-app DOM control, and fast search."""

    domain = "browser_dom"

    def __init__(self, controller: ChromeDOMController | None = None) -> None:
        self.controller = controller or ChromeDOMController()
        self.web_apps = WebAppDOMController(self.controller)

    def close(self) -> None:
        self.controller.close()

    def get_tools(self) -> list[ToolDefinition]:
        return [
            ToolDefinition(
                name="list_chrome_profiles",
                description="List locally available Google Chrome user profiles discovered from Chrome's Local State.",
                parameters={},
                permission_tier=PermissionTier.READ_ONLY,
                source="browser_dom",
                handler=self.tool_list_chrome_profiles,
            ),
            ToolDefinition(
                name="browser_open_chrome",
                description=(
                    "Open Google Chrome with a chosen profile and attach localhost CDP DOM control "
                    "(asks which profile to choose when multiple profiles exist and none is specified)."
                ),
                parameters={
                    "profile": {
                        "type": "string",
                        "required": False,
                        "description": "Chrome profile name, email, number, or directory (e.g., Personal, Work, Default, Profile 1).",
                    },
                    "url": {
                        "type": "string",
                        "required": False,
                        "description": "Optional http:// or https:// URL to open right after launching Chrome.",
                    },
                    "search_query": {
                        "type": "string",
                        "required": False,
                        "description": "Optional search query to run right after launching Chrome.",
                    },
                    "engine": {
                        "type": "string",
                        "required": False,
                        "description": "Search engine ('fast' for lowest-latency DuckDuckGo HTML, or 'google', 'ddg', 'bing').",
                    },
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="browser_dom",
                handler=self.tool_browser_open_chrome,
            ),
            ToolDefinition(
                name="browser_list_tabs",
                description="List all currently open tabs in the CDP-controlled Chrome browser.",
                parameters={},
                permission_tier=PermissionTier.READ_ONLY,
                source="browser_dom",
                handler=self.tool_browser_list_tabs,
            ),
            ToolDefinition(
                name="browser_new_tab",
                description="Open a new tab in the active Chrome window (optionally navigating to an http/https URL).",
                parameters={
                    "url": {
                        "type": "string",
                        "required": False,
                        "description": "Optional http:// or https:// URL to open in the new tab.",
                    },
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="browser_dom",
                handler=self.tool_browser_new_tab,
            ),
            ToolDefinition(
                name="browser_switch_tab",
                description="Switch focus to an open Chrome tab by tab number, title keyword, or URL keyword.",
                parameters={
                    "target": {
                        "type": "string",
                        "required": True,
                        "description": "Tab number (1-based) or title/URL keyword.",
                    },
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="browser_dom",
                handler=self.tool_browser_switch_tab,
            ),
            ToolDefinition(
                name="browser_close_tab",
                description="Close the active Chrome tab or a specific tab by number or title keyword.",
                parameters={
                    "target": {
                        "type": "string",
                        "required": False,
                        "description": "Optional tab number, title keyword, or 'current'.",
                    },
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="browser_dom",
                handler=self.tool_browser_close_tab,
            ),
            ToolDefinition(
                name="browser_search",
                description=(
                    "Search in the active or a new Chrome tab using the lowest-latency search engine "
                    "and return structured DOM search results and numbered links (no screenshots)."
                ),
                parameters={
                    "query": {
                        "type": "string",
                        "required": True,
                        "description": "Search query text.",
                    },
                    "new_tab": {
                        "type": "boolean",
                        "required": False,
                        "description": "Set true to open a new Chrome tab before searching.",
                    },
                    "engine": {
                        "type": "string",
                        "required": False,
                        "description": "Search engine ('fast', 'google', 'ddg', 'bing'). Defaults to 'fast'.",
                    },
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="browser_dom",
                handler=self.tool_browser_search,
            ),
            ToolDefinition(
                name="browser_read_page",
                description=(
                    "Read the live DOM text, headings, URL, and numbered interactive elements of the active Chrome tab "
                    "(without screenshots). Optionally checks whether a specific term exists on the page."
                ),
                parameters={
                    "question": {
                        "type": "string",
                        "required": False,
                        "description": "Optional question about the current page content.",
                    },
                    "check_term": {
                        "type": "string",
                        "required": False,
                        "description": "Optional term/phrase to check for presence on the active page.",
                    },
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="browser_dom",
                handler=self.tool_browser_read_page,
            ),
            ToolDefinition(
                name="browser_click",
                description="Click a link, button, or interactive DOM element in the active Chrome tab by element number (#1, first link) or visible text.",
                parameters={
                    "target": {
                        "type": "string",
                        "required": True,
                        "description": "Element number (#2, first link) or visible link/button text.",
                    },
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="browser_dom",
                handler=self.tool_browser_click,
            ),
            ToolDefinition(
                name="browser_type",
                description="Type text into an input or search box in the active Chrome tab by label, placeholder, or element index, optionally submitting.",
                parameters={
                    "text": {
                        "type": "string",
                        "required": True,
                        "description": "Text to enter into the input field.",
                    },
                    "target": {
                        "type": "string",
                        "required": False,
                        "description": "Optional field label, placeholder, or element number.",
                    },
                    "submit": {
                        "type": "boolean",
                        "required": False,
                        "description": "Set true to submit the form / press Enter after typing.",
                    },
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="browser_dom",
                handler=self.tool_browser_type,
            ),
            ToolDefinition(
                name="browser_scroll",
                description="Scroll the active Chrome tab up, down, to top, or to bottom.",
                parameters={
                    "direction": {
                        "type": "string",
                        "required": False,
                        "description": "Scroll direction: 'down', 'up', 'top', or 'bottom'.",
                    },
                    "amount": {
                        "type": "integer",
                        "required": False,
                        "description": "Scroll pixel distance (default 650).",
                    },
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="browser_dom",
                handler=self.tool_browser_scroll,
            ),
            ToolDefinition(
                name="ai_chat_control",
                description=(
                    "Control ChatGPT or Gemini inside Chrome without screenshots: open app, start a new chat, "
                    "list sidebar chats, open a previous chat by name, send a prompt, or read the latest reply."
                ),
                parameters={
                    "app": {"type": "string", "required": True, "description": "'chatgpt' or 'gemini'."},
                    "action": {
                        "type": "string",
                        "required": False,
                        "description": "'open', 'new_chat', 'list_chats', 'open_chat', 'send_prompt', or 'read_reply'.",
                    },
                    "chat_name": {"type": "string", "required": False, "description": "Previous chat name to open."},
                    "prompt": {"type": "string", "required": False, "description": "Prompt text to send."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="browser_dom",
                handler=self.tool_ai_chat_control,
            ),
            ToolDefinition(
                name="web_app_control",
                description=(
                    "Control YouTube, Gmail, Google Drive, WhatsApp Web, or Discord inside Chrome via live DOM: "
                    "open, search, play/pause YouTube, open chats/videos/emails, read messages, or send messages."
                ),
                parameters={
                    "app": {"type": "string", "required": True, "description": "'youtube', 'gmail', 'drive', 'whatsapp', or 'discord'."},
                    "action": {
                        "type": "string",
                        "required": False,
                        "description": "'open', 'search', 'play', 'pause', 'play_pause', 'open_video', 'open_chat', 'open_item', 'read', or 'send_message'.",
                    },
                    "query": {"type": "string", "required": False, "description": "Search query."},
                    "target": {"type": "string", "required": False, "description": "Chat/channel/video/email target."},
                    "message": {"type": "string", "required": False, "description": "Message text to send (requires confirmation)."},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="browser_dom",
                handler=self.tool_web_app_control,
            ),
        ]

    def tool_list_chrome_profiles(self, _args: dict[str, Any]) -> dict[str, Any]:
        return self.controller.list_profiles_result()

    def tool_browser_open_chrome(self, args: dict[str, Any]) -> dict[str, Any]:
        return self.controller.open_chrome(
            profile=str(args.get("profile") or ""),
            url=str(args.get("url") or ""),
            search_query=str(args.get("search_query") or ""),
            engine=str(args.get("engine") or "fast"),
        )

    def tool_browser_list_tabs(self, _args: dict[str, Any]) -> dict[str, Any]:
        return self.controller.list_tabs()

    def tool_browser_new_tab(self, args: dict[str, Any]) -> dict[str, Any]:
        return self.controller.new_tab(url=str(args.get("url") or ""))

    def tool_browser_switch_tab(self, args: dict[str, Any]) -> dict[str, Any]:
        return self.controller.switch_tab(target=str(args.get("target") or ""))

    def tool_browser_close_tab(self, args: dict[str, Any]) -> dict[str, Any]:
        return self.controller.close_tab(target=str(args.get("target") or ""))

    def tool_browser_search(self, args: dict[str, Any]) -> dict[str, Any]:
        return self.controller.search(
            query=str(args.get("query") or ""),
            new_tab=bool(args.get("new_tab", False)),
            engine=str(args.get("engine") or "fast"),
        )

    def tool_browser_read_page(self, args: dict[str, Any]) -> dict[str, Any]:
        return self.controller.read_page(
            question=str(args.get("question") or ""),
            check_term=str(args.get("check_term") or ""),
        )

    def tool_browser_click(self, args: dict[str, Any]) -> dict[str, Any]:
        return self.controller.click(target=str(args.get("target") or ""))

    def tool_browser_type(self, args: dict[str, Any]) -> dict[str, Any]:
        return self.controller.type_text(
            text=str(args.get("text") or ""),
            target=str(args.get("target") or ""),
            submit=bool(args.get("submit", False)),
            allow_sensitive=bool(args.get("allow_sensitive", False)),
        )

    def tool_browser_scroll(self, args: dict[str, Any]) -> dict[str, Any]:
        return self.controller.scroll(
            direction=str(args.get("direction") or "down"),
            amount=int(args.get("amount", 650)),
        )

    def tool_ai_chat_control(self, args: dict[str, Any]) -> dict[str, Any]:
        return self.web_apps.ai_chat(
            app=str(args.get("app") or ""),
            action=str(args.get("action") or "open"),
            chat_name=str(args.get("chat_name") or ""),
            prompt=str(args.get("prompt") or ""),
        )

    def tool_web_app_control(self, args: dict[str, Any]) -> dict[str, Any]:
        return self.web_apps.web_app(
            app=str(args.get("app") or ""),
            action=str(args.get("action") or "open"),
            query=str(args.get("query") or ""),
            target=str(args.get("target") or ""),
            message=str(args.get("message") or ""),
        )
