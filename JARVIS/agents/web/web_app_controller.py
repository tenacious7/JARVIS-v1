"""Site-aware screenshot-free DOM controllers for ChatGPT, Gemini, YouTube, Gmail, Drive, WhatsApp & Discord.

Reuses the persistent Chrome CDP WebSocket pool (with Playwright fallback) so every action runs
directly against the user's logged-in Chrome tabs with targeted minimal DOM queries.
"""

from __future__ import annotations

import json
import urllib.parse
from typing import Any

from agents.web.chrome_dom_controller import ChromeDOMController
from core.jarvis_persona import witty_ai_chat_reply, witty_web_app_reply

_AI_APPS: dict[str, dict[str, Any]] = {
    "chatgpt": {
        "label": "ChatGPT",
        "domains": ("chatgpt.com", "chat.openai.com"),
        "url": "https://chatgpt.com/",
    },
    "gemini": {
        "label": "Gemini",
        "domains": ("gemini.google.com",),
        "url": "https://gemini.google.com/app",
    },
}

_WEB_APPS: dict[str, dict[str, Any]] = {
    "youtube": {
        "label": "YouTube",
        "domains": ("youtube.com", "youtu.be"),
        "url": "https://www.youtube.com/",
    },
    "gmail": {
        "label": "Gmail",
        "domains": ("mail.google.com",),
        "url": "https://mail.google.com/mail/u/0/#inbox",
    },
    "drive": {
        "label": "Google Drive",
        "domains": ("drive.google.com",),
        "url": "https://drive.google.com/drive/my-drive",
    },
    "whatsapp": {
        "label": "WhatsApp Web",
        "domains": ("web.whatsapp.com",),
        "url": "https://web.whatsapp.com/",
    },
    "discord": {
        "label": "Discord",
        "domains": ("discord.com",),
        "url": "https://discord.com/channels/@me",
    },
}


class WebAppDOMController:
    """High-speed, site-aware DOM automation for AI chats and daily web apps inside Chrome."""

    def __init__(self, chrome: ChromeDOMController) -> None:
        self.chrome = chrome

    # ------------------------------------------------------------------
    # ChatGPT & Gemini Control
    # ------------------------------------------------------------------

    def ai_chat(
        self,
        app: str,
        action: str = "open",
        chat_name: str = "",
        prompt: str = "",
    ) -> dict[str, Any]:
        app_key = (app or "").strip().lower()
        if app_key in ("gpt", "chat gpt", "openai"):
            app_key = "chatgpt"
        elif app_key in ("google gemini", "bard"):
            app_key = "gemini"

        cfg = _AI_APPS.get(app_key)
        if not cfg:
            return {
                "source_type": "local_browser",
                "ok": False,
                "detail": f"Unsupported AI app '{app}'. Try ChatGPT or Gemini.",
            }

        label = cfg["label"]
        act = (action or "open").strip().lower()

        try:
            tab, opened_new = self.chrome.open_or_focus_site(cfg["domains"], cfg["url"])
        except Exception as exc:
            return {"source_type": "local_browser", "ok": False, "app": app_key, "detail": str(exc)}

        if act == "open":
            return {
                "source_type": "local_browser",
                "ok": True,
                "app": app_key,
                "action": "open",
                "opened_new_tab": opened_new,
                "url": tab.url or cfg["url"],
                "detail": witty_ai_chat_reply(label, "open"),
            }

        if act == "new_chat":
            res = self._ai_click_new_chat(tab, app_key)
            if not res.get("ok"):
                return {
                    "source_type": "local_browser",
                    "ok": False,
                    "app": app_key,
                    "action": "new_chat",
                    "detail": str(res.get("detail") or f"Could not start a new chat in {label}."),
                }
            self.chrome.invalidate_snapshot_cache(tab.tab_id)
            return {
                "source_type": "local_browser",
                "ok": True,
                "app": app_key,
                "action": "new_chat",
                "url": str(res.get("url") or cfg["url"]),
                "detail": witty_ai_chat_reply(label, "new_chat"),
            }

        if act == "list_chats":
            chats_res = self._ai_list_sidebar_chats(tab, app_key)
            if not chats_res.get("ok"):
                return {
                    "source_type": "local_browser",
                    "ok": False,
                    "app": app_key,
                    "action": "list_chats",
                    "detail": str(chats_res.get("detail") or f"Could not read {label} chat history."),
                }
            chats = chats_res.get("chats") or []
            return {
                "source_type": "local_browser",
                "ok": True,
                "app": app_key,
                "action": "list_chats",
                "chats": chats,
                "count": len(chats),
                "detail": f"Found {len(chats)} recent {label} chat(s)." if chats else f"No sidebar chats visible in {label} (check if you're signed in or the sidebar is open).",
            }

        if act == "open_chat":
            target_name = (chat_name or "").strip()
            if not target_name:
                return {
                    "source_type": "local_browser",
                    "ok": False,
                    "app": app_key,
                    "action": "open_chat",
                    "detail": f"Tell me which {label} chat name you'd like to open.",
                }
            open_res = self._ai_open_named_chat(tab, app_key, target_name)
            if not open_res.get("ok"):
                return {
                    "source_type": "local_browser",
                    "ok": False,
                    "app": app_key,
                    "action": "open_chat",
                    "available_chats": open_res.get("available_chats") or [],
                    "detail": str(open_res.get("detail") or f"Couldn't find a {label} chat matching '{target_name}'."),
                }
            self.chrome.invalidate_snapshot_cache(tab.tab_id)
            matched_title = str(open_res.get("title") or target_name)
            return {
                "source_type": "local_browser",
                "ok": True,
                "app": app_key,
                "action": "open_chat",
                "chat_title": matched_title,
                "url": str(open_res.get("url") or tab.url),
                "detail": witty_ai_chat_reply(label, "open_chat", matched_title),
            }

        if act == "send_prompt":
            clean_prompt = (prompt or "").strip()
            if not clean_prompt:
                return {"source_type": "local_browser", "ok": False, "app": app_key, "detail": "Prompt cannot be empty."}
            send_res = self._ai_send_prompt(tab, app_key, clean_prompt)
            if not send_res.get("ok"):
                return {
                    "source_type": "local_browser",
                    "ok": False,
                    "app": app_key,
                    "action": "send_prompt",
                    "detail": str(send_res.get("detail") or f"Could not send prompt to {label}."),
                }
            self.chrome.invalidate_snapshot_cache(tab.tab_id)
            return {
                "source_type": "local_browser",
                "ok": True,
                "app": app_key,
                "action": "send_prompt",
                "prompt": clean_prompt,
                "detail": witty_ai_chat_reply(label, "send_prompt"),
            }

        if act == "read_reply":
            reply_res = self._ai_read_latest_reply(tab, app_key)
            if not reply_res.get("ok"):
                return {
                    "source_type": "local_browser",
                    "ok": False,
                    "app": app_key,
                    "action": "read_reply",
                    "detail": str(reply_res.get("detail") or f"No {label} reply found on the page yet."),
                }
            return {
                "source_type": "local_browser",
                "ok": True,
                "app": app_key,
                "action": "read_reply",
                "reply": str(reply_res.get("reply") or ""),
                "detail": f"Latest {label} reply:",
            }

        return {"source_type": "local_browser", "ok": False, "app": app_key, "detail": f"Unknown AI chat action '{act}'."}

    def _ai_click_new_chat(self, tab: Any, app_key: str) -> dict[str, Any]:
        payload = json.dumps({"app": app_key})
        js = f"""
(() => {{
  const req = {payload};
  const clean = (s) => String(s || "").replace(/\\s+/g, " ").trim().toLowerCase();
  const selectors = req.app === "chatgpt"
    ? ['a[data-testid="create-new-chat-button"]', 'button[data-testid="create-new-chat-button"]', 'a[href="/"]', 'button[aria-label*="New chat" i]', 'a[aria-label*="New chat" i]']
    : ['button[aria-label*="New chat" i]', 'a[aria-label*="New chat" i]', 'a[href="/app"]', '[data-test-id="new-chat-button"]'];
  for (const sel of selectors) {{
    const el = document.querySelector(sel);
    if (el) {{
      el.click();
      return {{ ok: true, method: sel, url: location.href }};
    }}
  }}
  const candidates = Array.from(document.querySelectorAll("a, button, [role='button']"));
  for (const el of candidates) {{
    const txt = clean(el.innerText || el.getAttribute("aria-label") || el.getAttribute("title"));
    if (txt === "new chat" || txt.startsWith("new chat")) {{
      el.click();
      return {{ ok: true, method: "text_match", url: location.href }};
    }}
  }}
  // Direct clean navigation fallback if sidebar is collapsed
  const target = req.app === "chatgpt" ? "https://chatgpt.com/" : "https://gemini.google.com/app";
  location.assign(target);
  return {{ ok: true, method: "navigate", url: target }};
}})()
"""
        try:
            return self.chrome._eval_with_fallback(tab, js) or {"ok": False}
        except Exception as exc:
            return {"ok": False, "detail": str(exc)}

    def _ai_list_sidebar_chats(self, tab: Any, app_key: str) -> dict[str, Any]:
        payload = json.dumps({"app": app_key})
        js = f"""
(() => {{
  const req = {payload};
  const clean = (s) => String(s || "").replace(/\\s+/g, " ").trim();
  const sels = req.app === "chatgpt"
    ? ['nav a[href*="/c/"]', 'aside a[href*="/c/"]', 'nav li a']
    : ['a[href*="/app/"]', 'side-navigation-content a', '[role="navigation"] a', 'nav a', '[data-test-id*="conversation"]'];
  const seen = new Set();
  const chats = [];
  for (const sel of sels) {{
    for (const el of document.querySelectorAll(sel)) {{
      const title = clean(el.innerText || el.getAttribute("aria-label") || el.getAttribute("title") || "");
      if (!title || title.length < 2) continue;
      const low = title.toLowerCase();
      if (["new chat", "explore gpts", "settings", "help", "upgrade", "activity"].includes(low)) continue;
      if (seen.has(low)) continue;
      seen.add(low);
      chats.push({{ index: chats.length + 1, title: title.slice(0, 100), href: el.href || "" }});
      if (chats.length >= 25) break;
    }}
    if (chats.length >= 25) break;
  }}
  return {{ ok: true, chats }};
}})()
"""
        try:
            return self.chrome._eval_with_fallback(tab, js) or {"ok": False}
        except Exception as exc:
            return {"ok": False, "detail": str(exc)}

    def _ai_open_named_chat(self, tab: Any, app_key: str, chat_name: str) -> dict[str, Any]:
        payload = json.dumps({"app": app_key, "query": chat_name})
        js = f"""
(() => {{
  const req = {payload};
  const clean = (s) => String(s || "").replace(/\\s+/g, " ").trim();
  const q = clean(req.query).toLowerCase();
  const qWords = q.split(/\\s+/).filter((w) => w.length >= 2);
  const sels = req.app === "chatgpt"
    ? ['nav a[href*="/c/"]', 'aside a[href*="/c/"]', 'nav li a']
    : ['a[href*="/app/"]', 'side-navigation-content a', '[role="navigation"] a', 'nav a', '[data-test-id*="conversation"]'];
  const nodes = [];
  const seen = new Set();
  for (const sel of sels) {{
    for (const el of document.querySelectorAll(sel)) {{
      const title = clean(el.innerText || el.getAttribute("aria-label") || el.getAttribute("title") || "");
      if (!title || title.length < 2) continue;
      const low = title.toLowerCase();
      if (["new chat", "explore gpts", "settings", "help", "upgrade"].includes(low)) continue;
      if (seen.has(low)) continue;
      seen.add(low);
      nodes.push({{ el, title, low }});
    }}
  }}
  let best = null;
  let bestScore = 0;
  for (const item of nodes) {{
    let score = 0;
    if (item.low === q) score = 100;
    else if (item.low.startsWith(q)) score = 80;
    else if (item.low.includes(q)) score = 65;
    else if (qWords.length > 0) {{
      const hits = qWords.filter((w) => item.low.includes(w)).length;
      if (hits > 0) score = Math.round((hits / qWords.length) * 55);
    }}
    if (score > bestScore) {{
      bestScore = score;
      best = item;
    }}
  }}
  if (!best || bestScore < 25) {{
    return {{
      ok: false,
      available_chats: nodes.slice(0, 8).map((n) => n.title),
      detail: nodes.length
        ? "No sidebar chat matched '" + req.query + "'. Visible chats: " + nodes.slice(0, 5).map((n) => n.title).join(", ")
        : "No chats visible in the sidebar. Make sure you're signed in and the sidebar is expanded."
    }};
  }}
  best.el.scrollIntoView({{ block: "center", behavior: "instant" }});
  best.el.click();
  return {{ ok: true, title: best.title, url: best.el.href || location.href }};
}})()
"""
        try:
            return self.chrome._eval_with_fallback(tab, js) or {"ok": False}
        except Exception as exc:
            return {"ok": False, "detail": str(exc)}

    def _ai_send_prompt(self, tab: Any, app_key: str, prompt: str) -> dict[str, Any]:
        payload = json.dumps({"app": app_key, "prompt": prompt})
        js = f"""
(() => {{
  const req = {payload};
  const sels = req.app === "chatgpt"
    ? ['#prompt-textarea', 'textarea[data-id]', 'div[contenteditable="true"][id*="prompt"]', 'div[contenteditable="true"]']
    : ['rich-textarea div[contenteditable="true"]', 'div[contenteditable="true"][role="textbox"]', 'textarea', 'div[contenteditable="true"]'];
  let box = null;
  for (const sel of sels) {{
    box = document.querySelector(sel);
    if (box) break;
  }}
  if (!box) return {{ ok: false, detail: "Could not find the chat input box (check that you're logged in)." }};
  box.focus();
  if (box.isContentEditable) {{
    box.textContent = req.prompt;
  }} else {{
    const proto = box.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
    if (setter) setter.call(box, req.prompt);
    else box.value = req.prompt;
  }}
  box.dispatchEvent(new Event("input", {{ bubbles: true }}));
  const sendSels = req.app === "chatgpt"
    ? ['button[data-testid="send-button"]', 'button[aria-label*="Send" i]']
    : ['button[aria-label*="Send" i]', 'button.send-button', 'button[mattooltip*="Send" i]'];
  let sent = false;
  for (const sel of sendSels) {{
    const btn = document.querySelector(sel);
    if (btn && !btn.disabled) {{ btn.click(); sent = true; break; }}
  }}
  if (!sent) {{
    box.dispatchEvent(new KeyboardEvent("keydown", {{ key: "Enter", code: "Enter", keyCode: 13, bubbles: true }}));
  }}
  return {{ ok: true, sent: true }};
}})()
"""
        try:
            return self.chrome._eval_with_fallback(tab, js) or {"ok": False}
        except Exception as exc:
            return {"ok": False, "detail": str(exc)}

    def _ai_read_latest_reply(self, tab: Any, app_key: str) -> dict[str, Any]:
        payload = json.dumps({"app": app_key})
        js = f"""
(() => {{
  const req = {payload};
  const clean = (s) => String(s || "").replace(/[ \\t]+/g, " ").replace(/\\n{{3,}}/g, "\\n\\n").trim();
  const sels = req.app === "chatgpt"
    ? ['[data-message-author-role="assistant"]', 'article .markdown']
    : ['model-response .markdown', 'message-content', '.response-content'];
  for (const sel of sels) {{
    const nodes = Array.from(document.querySelectorAll(sel));
    if (nodes.length > 0) {{
      const txt = clean(nodes[nodes.length - 1].innerText || "");
      if (txt) return {{ ok: true, reply: txt.slice(0, 2200) }};
    }}
  }}
  return {{ ok: false, detail: "No assistant reply found in the open chat yet." }};
}})()
"""
        try:
            return self.chrome._eval_with_fallback(tab, js) or {"ok": False}
        except Exception as exc:
            return {"ok": False, "detail": str(exc)}

    # ------------------------------------------------------------------
    # YouTube, Gmail, Google Drive, WhatsApp Web & Discord Control
    # ------------------------------------------------------------------

    def web_app(
        self,
        app: str,
        action: str = "open",
        query: str = "",
        target: str = "",
        message: str = "",
    ) -> dict[str, Any]:
        app_key = (app or "").strip().lower()
        if app_key in ("google drive", "gdrive"):
            app_key = "drive"
        elif app_key in ("whatsapp web", "wa"):
            app_key = "whatsapp"
        elif app_key in ("yt",):
            app_key = "youtube"

        cfg = _WEB_APPS.get(app_key)
        if not cfg:
            return {
                "source_type": "local_browser",
                "ok": False,
                "detail": f"Unsupported web app '{app}'. Supported: YouTube, Gmail, Google Drive, WhatsApp, Discord.",
            }

        label = cfg["label"]
        act = (action or "open").strip().lower()

        if app_key == "youtube":
            return self._control_youtube(cfg, act, query=query, target=target)
        if app_key in ("gmail", "drive"):
            return self._control_google_workspace_dom(app_key, cfg, act, query=query, target=target)
        if app_key in ("whatsapp", "discord"):
            return self._control_messenger_dom(app_key, cfg, act, target=target or query, message=message)

        return {"source_type": "local_browser", "ok": False, "detail": f"Unsupported action '{act}' for {label}."}

    def _control_youtube(self, cfg: dict[str, Any], act: str, query: str = "", target: str = "") -> dict[str, Any]:
        if act == "search" and query.strip():
            search_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(query.strip())}"
            try:
                tab, _ = self.chrome.open_or_focus_site(cfg["domains"], search_url)
                if "search_query=" not in (tab.url or "") or urllib.parse.quote_plus(query.strip()).lower() not in (tab.url or "").lower():
                    self.chrome._eval_with_fallback(tab, "document.title", navigate_url=search_url)
                    self.chrome.invalidate_snapshot_cache(tab.tab_id)
                res = self.chrome._eval_with_fallback(
                    tab,
                    """
(() => {
  const clean = (s) => String(s || "").replace(/\\s+/g, " ").trim();
  const vids = Array.from(document.querySelectorAll('a#video-title'))
    .map((a, idx) => ({ index: idx + 1, title: clean(a.textContent || a.title), href: a.href || "" }))
    .filter((v) => v.title && v.href.includes("watch"))
    .slice(0, 6);
  return { ok: true, videos: vids };
})()
""",
                ) or {}
                vids = res.get("videos") or []
                return {
                    "source_type": "local_browser",
                    "ok": True,
                    "app": "youtube",
                    "action": "search",
                    "query": query.strip(),
                    "videos": vids,
                    "detail": f"YouTube search for '{query.strip()}' ready ({len(vids)} videos).",
                }
            except Exception as exc:
                return {"source_type": "local_browser", "ok": False, "app": "youtube", "detail": str(exc)}

        try:
            tab, _ = self.chrome.open_or_focus_site(cfg["domains"], cfg["url"])
        except Exception as exc:
            return {"source_type": "local_browser", "ok": False, "app": "youtube", "detail": str(exc)}

        if act == "open":
            return {"source_type": "local_browser", "ok": True, "app": "youtube", "action": "open", "detail": witty_web_app_reply("YouTube", "open")}

        if act in ("play", "pause", "play_pause"):
            js = f"""
(() => {{
  const v = document.querySelector("video");
  if (!v) return {{ ok: false, detail: "No YouTube video player is open right now." }};
  const act = {json.dumps(act)};
  if (act === "pause") v.pause();
  else if (act === "play") v.play();
  else {{ if (v.paused) v.play(); else v.pause(); }}
  return {{ ok: true, paused: v.paused, title: document.title.replace(/ - YouTube$/, "") }};
}})()
"""
            res = self.chrome._eval_with_fallback(tab, js) or {}
            if not res.get("ok"):
                return {"source_type": "local_browser", "ok": False, "app": "youtube", "detail": str(res.get("detail") or "No video found.")}
            eff = "pause" if res.get("paused") else "play"
            return {
                "source_type": "local_browser",
                "ok": True,
                "app": "youtube",
                "action": eff,
                "title": res.get("title", ""),
                "detail": witty_web_app_reply("YouTube", eff),
            }

        if act == "open_video":
            want = (target or query or "1").strip()
            js = f"""
(() => {{
  const clean = (s) => String(s || "").replace(/\\s+/g, " ").trim();
  const want = {json.dumps(want)}.toLowerCase();
  const vids = Array.from(document.querySelectorAll('a#video-title')).filter((a) => a.href && a.href.includes("watch"));
  if (!vids.length) return {{ ok: false, detail: "No videos listed on this YouTube page." }};
  let chosen = null;
  const ordMap = {{ first: 1, "1st": 1, second: 2, "2nd": 2, third: 3, "3rd": 3, fourth: 4, fifth: 5 }};
  const numM = want.match(/^(?:#|video\\s+)?(\\d+)$/);
  if (numM) chosen = vids[parseInt(numM[1], 10) - 1] || null;
  else if (ordMap[want.replace(/\\s+video$/, "")]) chosen = vids[ordMap[want.replace(/\\s+video$/, "")] - 1] || null;
  else chosen = vids.find((a) => clean(a.textContent || a.title).toLowerCase().includes(want)) || vids[0];
  if (!chosen) return {{ ok: false, detail: "Could not find that YouTube video." }};
  const title = clean(chosen.textContent || chosen.title);
  chosen.click();
  return {{ ok: true, title, href: chosen.href }};
}})()
"""
            res = self.chrome._eval_with_fallback(tab, js) or {}
            if not res.get("ok"):
                return {"source_type": "local_browser", "ok": False, "app": "youtube", "detail": str(res.get("detail") or "No video found.")}
            self.chrome.invalidate_snapshot_cache(tab.tab_id)
            return {
                "source_type": "local_browser",
                "ok": True,
                "app": "youtube",
                "action": "open_video",
                "title": res.get("title", ""),
                "detail": witty_web_app_reply("YouTube", "open_video", str(res.get("title") or "")),
            }

        # read status
        snap = self.chrome.read_page(question="video title")
        return {
            "source_type": "local_browser",
            "ok": bool(snap.get("ok")),
            "app": "youtube",
            "action": "read",
            "title": snap.get("title", ""),
            "url": snap.get("url", ""),
            "detail": f"Currently on YouTube: {snap.get('title', 'YouTube')}.",
        }

    def _control_google_workspace_dom(
        self, app_key: str, cfg: dict[str, Any], act: str, query: str = "", target: str = ""
    ) -> dict[str, Any]:
        label = cfg["label"]
        try:
            tab, _ = self.chrome.open_or_focus_site(cfg["domains"], cfg["url"])
        except Exception as exc:
            return {"source_type": "local_browser", "ok": False, "app": app_key, "detail": str(exc)}

        if act == "open":
            return {"source_type": "local_browser", "ok": True, "app": app_key, "action": "open", "detail": witty_web_app_reply(label, "open")}

        if act == "search" and query.strip():
            q = query.strip()
            target_url = (
                f"https://mail.google.com/mail/u/0/#search/{urllib.parse.quote(q)}"
                if app_key == "gmail"
                else f"https://drive.google.com/drive/search?q={urllib.parse.quote(q)}"
            )
            self.chrome._eval_with_fallback(tab, "document.title", navigate_url=target_url)
            self.chrome.invalidate_snapshot_cache(tab.tab_id)
            items = self._extract_google_items(tab, app_key)
            return {
                "source_type": "local_browser",
                "ok": True,
                "app": app_key,
                "action": "search",
                "query": q,
                "items": items,
                "detail": f"Searched {label} for '{q}' ({len(items)} visible item(s)).",
            }

        if act == "read":
            items = self._extract_google_items(tab, app_key)
            return {
                "source_type": "local_browser",
                "ok": True,
                "app": app_key,
                "action": "read",
                "items": items,
                "detail": f"Top {len(items)} item(s) in {label}:" if items else f"{label} is open, no items visible (check sign-in).",
            }

        if act == "open_item" and (target or query):
            return self.chrome.click(target or query)

        return {"source_type": "local_browser", "ok": True, "app": app_key, "action": act, "detail": witty_web_app_reply(label, act)}

    def _extract_google_items(self, tab: Any, app_key: str) -> list[str]:
        js = (
            """
(() => {
  const clean = (s) => String(s || "").replace(/\\s+/g, " ").trim();
  const rows = Array.from(document.querySelectorAll('tr.zA, [role="row"]')).slice(0, 8);
  return rows.map((r) => clean(r.innerText)).filter((t) => t.length > 3).map((t) => t.slice(0, 120));
})()
"""
            if app_key == "gmail"
            else """
(() => {
  const clean = (s) => String(s || "").replace(/\\s+/g, " ").trim();
  const rows = Array.from(document.querySelectorAll('[role="row"], [data-tooltip]')).slice(0, 10);
  return rows.map((r) => clean(r.getAttribute("aria-label") || r.innerText)).filter((t) => t.length > 2).slice(0, 8).map((t) => t.slice(0, 120));
})()
"""
        )
        try:
            items = self.chrome._eval_with_fallback(tab, js)
            return items if isinstance(items, list) else []
        except Exception:
            return []

    def _control_messenger_dom(
        self, app_key: str, cfg: dict[str, Any], act: str, target: str = "", message: str = ""
    ) -> dict[str, Any]:
        label = cfg["label"]
        try:
            tab, _ = self.chrome.open_or_focus_site(cfg["domains"], cfg["url"])
        except Exception as exc:
            return {"source_type": "local_browser", "ok": False, "app": app_key, "detail": str(exc)}

        if act == "open":
            return {"source_type": "local_browser", "ok": True, "app": app_key, "action": "open", "detail": witty_web_app_reply(label, "open")}

        if act == "open_chat":
            want = (target or "").strip()
            if not want:
                return {"source_type": "local_browser", "ok": False, "app": app_key, "detail": f"Which {label} chat or channel should I open?"}
            payload = json.dumps({"app": app_key, "target": want})
            js = f"""
(() => {{
  const req = {payload};
  const clean = (s) => String(s || "").replace(/\\s+/g, " ").trim();
  const q = req.target.toLowerCase();
  const sels = req.app === "whatsapp"
    ? ['[role="listitem"] span[title]', '#pane-side span[title]', '[role="gridcell"] span[title]']
    : ['a[data-list-item-id*="channels"]', 'a[href*="/channels/"]', 'nav a', '[role="listitem"]'];
  for (const sel of sels) {{
    for (const el of document.querySelectorAll(sel)) {{
      const name = clean(el.getAttribute("title") || el.getAttribute("aria-label") || el.innerText || "");
      if (name && name.toLowerCase().includes(q)) {{
        el.scrollIntoView({{ block: "center", behavior: "instant" }});
        el.click();
        return {{ ok: true, chat: name.slice(0, 80) }};
      }}
    }}
  }}
  return {{ ok: false, detail: "Couldn't find '" + req.target + "' in " + req.app + ". Check that you're logged in." }};
}})()
"""
            res = self.chrome._eval_with_fallback(tab, js) or {}
            if not res.get("ok"):
                return {"source_type": "local_browser", "ok": False, "app": app_key, "detail": str(res.get("detail") or f"Chat '{want}' not found.")}
            self.chrome.invalidate_snapshot_cache(tab.tab_id)
            chat_found = str(res.get("chat") or want)
            return {
                "source_type": "local_browser",
                "ok": True,
                "app": app_key,
                "action": "open_chat",
                "chat": chat_found,
                "detail": witty_web_app_reply(label, "open_chat", chat_found),
            }

        if act == "read":
            js = (
                """
(() => {
  const clean = (s) => String(s || "").replace(/\\s+/g, " ").trim();
  const msgs = Array.from(document.querySelectorAll('div.message-in, div.message-out, [data-testid="msg-container"]'))
    .slice(-6)
    .map((m) => clean(m.innerText).slice(0, 180))
    .filter(Boolean);
  return { ok: true, messages: msgs };
})()
"""
                if app_key == "whatsapp"
                else """
(() => {
  const clean = (s) => String(s || "").replace(/\\s+/g, " ").trim();
  const msgs = Array.from(document.querySelectorAll('[id^="message-content-"], [role="article"]'))
    .slice(-6)
    .map((m) => clean(m.innerText).slice(0, 180))
    .filter(Boolean);
  return { ok: true, messages: msgs };
})()
"""
            )
            res = self.chrome._eval_with_fallback(tab, js) or {}
            msgs = res.get("messages") or []
            return {
                "source_type": "local_browser",
                "ok": True,
                "app": app_key,
                "action": "read",
                "messages": msgs,
                "detail": f"Latest {len(msgs)} message(s) on {label}:" if msgs else f"No visible messages in the active {label} chat.",
            }

        if act == "send_message":
            msg_text = (message or "").strip()
            if not msg_text:
                return {"source_type": "local_browser", "ok": False, "app": app_key, "detail": "Message text cannot be empty."}
            if target:
                self._control_messenger_dom(app_key, cfg, "open_chat", target=target)
            payload = json.dumps({"app": app_key, "message": msg_text})
            js = f"""
(() => {{
  const req = {payload};
  const sels = req.app === "whatsapp"
    ? ['footer div[contenteditable="true"]', '[data-testid="conversation-compose-box-input"]']
    : ['div[role="textbox"][contenteditable="true"]', 'div[contenteditable="true"]'];
  let box = null;
  for (const sel of sels) {{ box = document.querySelector(sel); if (box) break; }}
  if (!box) return {{ ok: false, detail: "Message composer not found. Open a chat first." }};
  box.focus();
  box.textContent = req.message;
  box.dispatchEvent(new Event("input", {{ bubbles: true }}));
  box.dispatchEvent(new KeyboardEvent("keydown", {{ key: "Enter", code: "Enter", keyCode: 13, bubbles: true }}));
  return {{ ok: true }};
}})()
"""
            res = self.chrome._eval_with_fallback(tab, js) or {}
            if not res.get("ok"):
                return {"source_type": "local_browser", "ok": False, "app": app_key, "detail": str(res.get("detail") or "Failed to send message.")}
            return {
                "source_type": "local_browser",
                "ok": True,
                "app": app_key,
                "action": "send_message",
                "target": target or label,
                "detail": witty_web_app_reply(label, "send_message", target or label),
            }

        return {"source_type": "local_browser", "ok": False, "app": app_key, "detail": f"Unknown action '{act}' for {label}."}
