"""Screenshot-free Chrome DOM automation via localhost CDP (primary) with Playwright fallback.

Capabilities:
- Discovers real local Google Chrome profiles from Chrome's `Local State` JSON without reading
  cookies, passwords, or session tokens.
- Launches Chrome directly into a selected `--profile-directory` with `--remote-debugging-port`
  bound strictly to 127.0.0.1.
- Controls Chrome tabs and live DOM trees using a lightweight zero-dependency stdlib RFC 6455
  WebSocket client over Chrome DevTools Protocol (CDP), with automatic fallback to Python
  Playwright (`connect_over_cdp`) whenever Playwright is installed.
- Extracts structured page text, headings, and numbered interactive elements (`[1]`, `[2]`, ...)
  without capturing screenshots or requiring a vision model.
- Enforces strict URL scheme validation (`http://` / `https://` only) and blocks typing into
  sensitive password / payment fields unless explicitly allowed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import platform
import re
import secrets
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

_WS_MAGIC_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_MAX_PAGE_TEXT_CHARS = 4200
_MAX_INDEXED_ELEMENTS = 35

_SENSITIVE_FIELD_RE = re.compile(
    r"(?:password|passwd|passcode|pin|cvv|cvc|card[\s_-]?number|credit[\s_-]?card|ssn|otp|2fa|secret)",
    re.I,
)

# Lightweight DOM snapshot script injected via CDP Runtime.evaluate (zero screenshots).
# Tags visible interactive elements with data-jarvis-idx so click/type target exact DOM nodes.
_DOM_SNAPSHOT_JS = r"""
(() => {
  const MAX_TEXT = 4200;
  const MAX_ELEMS = 35;
  const clean = (s) => String(s || "").replace(/\s+/g, " ").trim();
  const isVisible = (el) => {
    if (!el || !el.getBoundingClientRect) return false;
    const style = window.getComputedStyle(el);
    if (!style || style.display === "none" || style.visibility === "hidden" || parseFloat(style.opacity || "1") === 0) {
      return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
  };

  document.querySelectorAll("[data-jarvis-idx]").forEach((n) => n.removeAttribute("data-jarvis-idx"));

  const headings = [];
  document.querySelectorAll("h1, h2, h3").forEach((h) => {
    if (headings.length < 10 && isVisible(h)) {
      const t = clean(h.innerText || h.textContent);
      if (t) headings.push(t.slice(0, 140));
    }
  });

  const interactiveSelector = "a[href], button, input, textarea, select, [role='button'], [role='link'], [role='textbox'], [role='searchbox']";
  const nodes = Array.from(document.querySelectorAll(interactiveSelector));
  const elements = [];
  for (const el of nodes) {
    if (elements.length >= MAX_ELEMS) break;
    if (!isVisible(el)) continue;
    const tag = (el.tagName || "").toLowerCase();
    const role = clean(el.getAttribute("role") || "");
    const inputType = tag === "input" ? clean(el.getAttribute("type") || "text").toLowerCase() : "";
    if (inputType === "hidden") continue;
    const labelText = clean(
      el.innerText ||
      el.getAttribute("aria-label") ||
      el.getAttribute("placeholder") ||
      el.getAttribute("title") ||
      el.getAttribute("name") ||
      el.value ||
      ""
    ).slice(0, 120);
    const href = tag === "a" ? clean(el.href || el.getAttribute("href") || "").slice(0, 260) : "";
    if (!labelText && tag !== "input" && tag !== "textarea") continue;
    const idx = elements.length + 1;
    el.setAttribute("data-jarvis-idx", String(idx));
    elements.push({
      index: idx,
      tag,
      role,
      input_type: inputType,
      text: labelText,
      placeholder: clean(el.getAttribute("placeholder") || "").slice(0, 80),
      aria_label: clean(el.getAttribute("aria-label") || "").slice(0, 80),
      href,
    });
  }

  const root = document.querySelector("main, article, [role='main']") || document.body;
  const rawText = root ? (root.innerText || root.textContent || "") : "";
  const lines = rawText.split(/\r?\n/).map(clean).filter(Boolean);
  let bodyText = lines.join("\n");
  const truncated = bodyText.length > MAX_TEXT;
  if (truncated) bodyText = bodyText.slice(0, MAX_TEXT);

  return {
    title: clean(document.title || ""),
    url: String(window.location.href || ""),
    ready_state: String(document.readyState || ""),
    scroll_y: Math.round(window.scrollY || 0),
    scroll_height: Math.round((document.documentElement && document.documentElement.scrollHeight) || 0),
    viewport_height: Math.round(window.innerHeight || 0),
    headings,
    text: bodyText,
    truncated,
    elements,
  };
})()
"""


@dataclass(frozen=True)
class ChromeProfileInfo:
    profile_dir: str
    display_name: str
    account_name: str = ""
    email: str = ""
    is_last_used: bool = False

    def label(self) -> str:
        extras = [v for v in (self.account_name, self.email) if v and v.lower() != self.display_name.lower()]
        if extras:
            return f"{self.display_name} ({extras[0]})"
        return self.display_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_dir": self.profile_dir,
            "display_name": self.display_name,
            "account_name": self.account_name,
            "email": self.email,
            "is_last_used": self.is_last_used,
            "label": self.label(),
        }


@dataclass(frozen=True)
class BrowserTabInfo:
    tab_id: str
    title: str
    url: str
    ws_url: str = ""
    active: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "tab_id": self.tab_id,
            "title": self.title,
            "url": self.url,
            "active": self.active,
        }


def validate_browser_url(raw_url: str) -> tuple[bool, str, str]:
    """Validate an http:// or https:// URL for safe browser navigation."""
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return False, "", "URL cannot be empty."
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        return False, "", "URL contains illegal control characters."
    if "://" not in cleaned and re.match(r"^[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+(?:/\S*)?$", cleaned):
        cleaned = f"https://{cleaned}"
    parsed = urllib.parse.urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, "", f"Blocked unsupported URL scheme '{scheme or 'none'}'. Only http:// and https:// are allowed."
    if not parsed.hostname:
        return False, "", "URL is missing a valid hostname."
    return True, cleaned, ""


def build_search_url(query: str, engine: str = "fast") -> tuple[str, str]:
    """Build a search URL favoring lowest DOM-load latency (DuckDuckGo HTML/Lite by default, Google on request)."""
    clean_q = (query or "").strip()
    encoded = urllib.parse.quote_plus(clean_q)
    eng = (engine or "fast").strip().lower()
    if eng == "google":
        return f"https://www.google.com/search?q={encoded}", "Google"
    if eng in ("ddg", "duckduckgo"):
        return f"https://duckduckgo.com/?q={encoded}", "DuckDuckGo"
    if eng == "bing":
        return f"https://www.bing.com/search?q={encoded}", "Bing"
    # Lowest-latency zero-JS, zero-CAPTCHA HTML search for fast DOM extraction
    return f"https://html.duckduckgo.com/html/?q={encoded}", "DuckDuckGo Fast HTML"


_RAG_STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "have", "what", "does",
        "about", "page", "site", "tab", "there", "where", "when", "which", "your",
        "into", "onto", "are", "was", "were", "will", "would", "could", "should",
        "they", "them", "their", "then", "than", "here", "just", "tell", "read",
    }
)


def rank_relevant_chunks(text: str, query: str, max_chars: int = 1200) -> str:
    """Select the highest-signal paragraphs matching a query for ultra-low-latency RAG."""
    cleaned_text = (text or "").strip()
    if not cleaned_text or len(cleaned_text) <= max_chars:
        return cleaned_text
    tokens = [
        tok for tok in re.findall(r"[a-z0-9_.\-]{2,}", (query or "").lower())
        if tok not in _RAG_STOPWORDS
    ]
    if not tokens:
        return cleaned_text[:max_chars].strip()

    paragraphs = [p.strip() for p in re.split(r"\n{1,}", cleaned_text) if len(p.strip()) >= 12]
    if not paragraphs:
        return cleaned_text[:max_chars].strip()

    scored: list[tuple[int, int, str]] = []
    for idx, para in enumerate(paragraphs):
        low = para.lower()
        hits = sum(2 if re.search(rf"\b{re.escape(t)}\b", low) else 1 for t in tokens if t in low)
        if hits > 0:
            scored.append((hits, -idx, para))

    if not scored:
        return cleaned_text[:max_chars].strip()

    scored.sort(reverse=True)
    chosen: list[str] = []
    total = 0
    for _score, _neg_idx, para in scored:
        if total + len(para) + 1 > max_chars and chosen:
            break
        chosen.append(para)
        total += len(para) + 1
    return "\n".join(chosen)[:max_chars].strip()


class _LocalCDPWebSocket:
    """Minimal zero-dependency RFC 6455 WebSocket client restricted strictly to localhost CDP endpoints."""

    def __init__(self, ws_url: str, timeout: float = 8.0) -> None:
        parsed = urllib.parse.urlparse(ws_url)
        if parsed.scheme != "ws":
            raise ValueError(f"Unsupported CDP WebSocket scheme: {parsed.scheme}")
        host = (parsed.hostname or "").lower()
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise PermissionError(f"Refusing non-localhost CDP WebSocket host '{host}'.")
        self._host = host
        self._port = parsed.port or 9222
        self._path = parsed.path or "/"
        if parsed.query:
            self._path += f"?{parsed.query}"
        self._timeout = timeout
        self._sock: socket.socket | None = None
        self._next_id = 1

    @property
    def is_connected(self) -> bool:
        return self._sock is not None

    def __enter__(self) -> "_LocalCDPWebSocket":
        self.connect()
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.close()

    def connect(self) -> None:
        sock = socket.create_connection((self._host, self._port), timeout=self._timeout)
        sock.settimeout(self._timeout)
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        req = (
            f"GET {self._path} HTTP/1.1\r\n"
            f"Host: {self._host}:{self._port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        sock.sendall(req)

        header_buf = bytearray()
        while b"\r\n\r\n" not in header_buf:
            chunk = sock.recv(4096)
            if not chunk:
                sock.close()
                raise ConnectionError("CDP WebSocket closed during handshake.")
            header_buf.extend(chunk)
            if len(header_buf) > 32768:
                sock.close()
                raise ConnectionError("CDP WebSocket handshake header too large.")

        head_bytes = bytes(header_buf[: header_buf.index(b"\r\n\r\n")])
        head_text = head_bytes.decode("latin-1", errors="replace")
        if " 101 " not in head_text.splitlines()[0]:
            sock.close()
            raise ConnectionError(f"CDP WebSocket handshake rejected: {head_text.splitlines()[0]}")

        expected_accept = base64.b64encode(
            hashlib.sha1((key + _WS_MAGIC_GUID).encode("ascii")).digest()
        ).decode("ascii")
        if expected_accept not in head_text:
            sock.close()
            raise ConnectionError("CDP WebSocket handshake Sec-WebSocket-Accept mismatch.")

        self._sock = sock

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._send_frame(0x8, b"")
            except Exception:
                pass
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None

    def _recv_exact(self, n: int) -> bytes:
        assert self._sock is not None
        buf = bytearray()
        while len(buf) < n:
            chunk = self._sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("CDP WebSocket closed unexpectedly.")
            buf.extend(chunk)
        return bytes(buf)

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        assert self._sock is not None
        mask_key = secrets.token_bytes(4)
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask_key)
        masked = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _recv_message(self) -> str:
        fragments: list[bytes] = []
        while True:
            b1, b2 = self._recv_exact(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask_key = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(length) if length else b""
            if masked:
                payload = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))

            if opcode == 0x9:  # Ping -> Pong
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:  # Pong
                continue
            if opcode == 0x8:  # Close
                raise ConnectionError("CDP WebSocket closed by Chrome.")
            fragments.append(payload)
            if fin:
                return b"".join(fragments).decode("utf-8", errors="replace")

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        msg = {"id": req_id, "method": method, "params": params or {}}
        self._send_frame(0x1, json.dumps(msg).encode("utf-8"))

        deadline = time.monotonic() + self._timeout
        while time.monotonic() < deadline:
            raw = self._recv_message()
            data = json.loads(raw)
            if data.get("id") == req_id:
                if "error" in data:
                    raise RuntimeError(f"CDP {method} error: {data['error']}")
                return data.get("result") or {}
        raise TimeoutError(f"CDP {method} timed out after {self._timeout}s.")


class ChromeDOMController:
    """Manages Chrome profile discovery, localhost CDP DOM control, and Playwright fallback."""

    def __init__(
        self,
        cdp_port: int = 9222,
        platform_name: str | None = None,
        user_data_dir: Path | None = None,
        chrome_executable: str | None = None,
        managed_profile_dir: Path | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        logger: logging.Logger | None = None,
    ) -> None:
        self.cdp_port = int(cdp_port)
        self._platform = platform_name or platform.system()
        self._custom_user_data_dir = user_data_dir
        self._custom_chrome_exe = chrome_executable
        self._managed_profile_dir = managed_profile_dir
        self._sleep = sleep_fn
        self._logger = logger or logging.getLogger("jarvis.browser.chrome")

        self.active_profile: ChromeProfileInfo | None = None
        self.active_tab_id: str | None = None
        self.last_snapshot: dict[str, Any] = {}
        self.last_engine_used: str = "cdp"
        self._ws_pool: dict[str, _LocalCDPWebSocket] = {}
        self._ws_lock = threading.Lock()
        self._snapshot_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._snapshot_ttl_seconds: float = 10.0

    def close(self) -> None:
        """Close all pooled persistent localhost CDP WebSocket connections cleanly."""
        with self._ws_lock:
            for ws in self._ws_pool.values():
                try:
                    ws.close()
                except Exception:
                    pass
            self._ws_pool.clear()
        self._snapshot_cache.clear()

    def invalidate_snapshot_cache(self, tab_id: str | None = None) -> None:
        if tab_id:
            self._snapshot_cache.pop(tab_id, None)
        else:
            self._snapshot_cache.clear()

    # ------------------------------------------------------------------
    # Chrome Detection & Profile Discovery (Local State JSON)
    # ------------------------------------------------------------------

    def get_chrome_user_data_dir(self) -> Path | None:
        if self._custom_user_data_dir is not None:
            return self._custom_user_data_dir
        if self._platform == "Windows":
            local = os.environ.get("LOCALAPPDATA", "")
            if local:
                return Path(local) / "Google" / "Chrome" / "User Data"
            return None
        if self._platform == "Darwin":
            return Path.home() / "Library" / "Application Support" / "Google" / "Chrome"
        return Path.home() / ".config" / "google-chrome"

    def find_chrome_executable(self) -> str | None:
        if self._custom_chrome_exe:
            return self._custom_chrome_exe
        if self._platform == "Windows":
            candidates = [
                Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            ]
            for c in candidates:
                if c.exists() and c.is_file():
                    return str(c)
        for name in ("chrome.exe", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            hit = shutil.which(name)
            if hit:
                return hit
        return None

    def discover_chrome_profiles(self) -> list[ChromeProfileInfo]:
        """Read real Chrome profiles from Chrome's Local State file (never touches passwords/cookies)."""
        user_data = self.get_chrome_user_data_dir()
        if user_data is None:
            return []
        local_state = user_data / "Local State"
        if not local_state.exists():
            # Fallback: check for Default / Profile N directories directly
            fallback: list[ChromeProfileInfo] = []
            if user_data.exists():
                for child in sorted(user_data.iterdir()):
                    if child.is_dir() and (child.name == "Default" or child.name.startswith("Profile ")):
                        fallback.append(ChromeProfileInfo(profile_dir=child.name, display_name=child.name))
            return fallback

        try:
            raw = json.loads(local_state.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError) as exc:
            self._logger.debug("Could not parse Chrome Local State: %s", exc)
            return []

        profile_section = raw.get("profile") if isinstance(raw, dict) else None
        info_cache = profile_section.get("info_cache") if isinstance(profile_section, dict) else None
        last_used = str(profile_section.get("last_used") or "") if isinstance(profile_section, dict) else ""
        if not isinstance(info_cache, dict):
            return []

        profiles: list[ChromeProfileInfo] = []
        for dir_key, meta in info_cache.items():
            if not isinstance(meta, dict):
                continue
            if dir_key.lower() in ("system profile", "guest profile"):
                continue
            display_name = str(meta.get("name") or meta.get("shortcut_name") or dir_key).strip() or dir_key
            account_name = str(meta.get("gaia_name") or meta.get("gaia_given_name") or "").strip()
            email = str(meta.get("user_name") or "").strip()
            profiles.append(
                ChromeProfileInfo(
                    profile_dir=str(dir_key),
                    display_name=display_name,
                    account_name=account_name,
                    email=email,
                    is_last_used=(str(dir_key) == last_used),
                )
            )

        # Put last-used profile first, then Default, then alphabetical
        profiles.sort(key=lambda p: (not p.is_last_used, p.profile_dir != "Default", p.display_name.lower()))
        return profiles

    @staticmethod
    def match_profile(choice: str, profiles: list[ChromeProfileInfo]) -> ChromeProfileInfo | None:
        """Match a user's profile choice by 1-based number, display name, account name, email, or folder."""
        cleaned = (choice or "").strip()
        if not cleaned or not profiles:
            return None

        low = cleaned.lower()
        # Exact profile_dir match first so "Profile 1" never collides with 1-based index 1 ("Default")
        for p in profiles:
            if low == p.profile_dir.lower():
                return p

        # Match "1", "#2", "option 1", "number 2" (and "profile 2" only if no literal folder matched above)
        m_num = re.match(r"^(?:#|option\s+|number\s+|profile\s+)?(\d+)$", cleaned, re.I)
        if m_num:
            idx = int(m_num.group(1))
            if 1 <= idx <= len(profiles):
                return profiles[idx - 1]

        # Strip trailing "profile" word ("work profile" -> "work")
        stripped = re.sub(r"\s+profile$", "", low).strip()

        # Exact match pass
        for p in profiles:
            fields = (
                p.display_name.lower(),
                p.account_name.lower(),
                p.profile_dir.lower(),
                p.email.lower(),
                p.email.split("@")[0].lower() if "@" in p.email else "",
            )
            if low in fields or (stripped and stripped in fields):
                return p

        # Substring match pass
        for p in profiles:
            haystack = f"{p.display_name} {p.account_name} {p.email} {p.profile_dir}".lower()
            if (stripped and stripped in haystack) or low in haystack:
                return p

        return None

    # ------------------------------------------------------------------
    # Low-Level CDP HTTP & WebSocket Primitives (Overridable in Tests)
    # ------------------------------------------------------------------

    @property
    def cdp_base_url(self) -> str:
        return f"http://127.0.0.1:{self.cdp_port}"

    def _cdp_http_json(self, path: str, method: str = "GET", timeout: float = 3.0) -> Any:
        url = f"{self.cdp_base_url}{path}"
        req = urllib.request.Request(url, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}

    def is_cdp_available(self) -> bool:
        try:
            data = self._cdp_http_json("/json/version", timeout=1.2)
            return isinstance(data, dict) and bool(data.get("Browser") or data.get("webSocketDebuggerUrl"))
        except Exception:
            return False

    def _get_pooled_ws(self, ws_url: str, timeout: float = 8.0) -> _LocalCDPWebSocket:
        ws = self._ws_pool.get(ws_url)
        if ws is not None and ws.is_connected:
            return ws
        ws = _LocalCDPWebSocket(ws_url, timeout=timeout)
        ws.connect()
        self._ws_pool[ws_url] = ws
        return ws

    def _drop_pooled_ws(self, ws_url: str) -> None:
        ws = self._ws_pool.pop(ws_url, None)
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    def _cdp_call_pooled(self, ws_url: str, method: str, params: dict[str, Any] | None = None, timeout: float = 8.0) -> dict[str, Any]:
        with self._ws_lock:
            for attempt in range(2):
                ws = self._get_pooled_ws(ws_url, timeout=timeout)
                try:
                    return ws.call(method, params)
                except Exception:
                    self._drop_pooled_ws(ws_url)
                    if attempt == 1:
                        raise
        raise RuntimeError(f"CDP {method} failed after reconnect.")

    def _cdp_eval_on_tab(self, ws_url: str, expression: str, timeout: float = 8.0) -> Any:
        res = self._cdp_call_pooled(
            ws_url,
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": True,
            },
            timeout=timeout,
        )
        if "exceptionDetails" in res:
            raise RuntimeError(f"DOM evaluation exception: {res['exceptionDetails']}")
        return (res.get("result") or {}).get("value")

    def _cdp_navigate_tab(self, ws_url: str, url: str, timeout: float = 8.0) -> None:
        self._cdp_call_pooled(ws_url, "Page.enable", timeout=timeout)
        self._cdp_call_pooled(ws_url, "Page.navigate", {"url": url}, timeout=timeout)

    def _launch_chrome_process(self, chrome_exe: str, profile_dir: str | None, user_data_dir: Path | None = None) -> None:
        cmd = [
            chrome_exe,
            f"--remote-debugging-port={self.cdp_port}",
            "--remote-allow-origins=http://127.0.0.1,http://localhost",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        if user_data_dir is not None:
            cmd.append(f"--user-data-dir={user_data_dir}")
        if profile_dir:
            cmd.append(f"--profile-directory={profile_dir}")
        subprocess.Popen(cmd, shell=False)

    # ------------------------------------------------------------------
    # Playwright Fallback Adapter (Used Automatically if Installed & CDP WS Fails)
    # ------------------------------------------------------------------

    @staticmethod
    def is_playwright_installed() -> bool:
        try:
            import playwright.sync_api  # type: ignore[import-not-found]  # noqa: F401
            return True
        except ImportError:
            return False

    def _playwright_eval(self, expression: str, navigate_url: str | None = None) -> Any:
        from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]

        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(self.cdp_base_url, timeout=6000)
            contexts = browser.contexts
            if not contexts:
                raise RuntimeError("No active Chrome context found over Playwright CDP.")
            pages = contexts[0].pages
            page = pages[-1] if pages else contexts[0].new_page()
            if navigate_url:
                page.goto(navigate_url, wait_until="domcontentloaded", timeout=10000)
            result = page.evaluate(expression)
            self.last_engine_used = "playwright_cdp"
            return result

    def _eval_with_fallback(self, tab: BrowserTabInfo, expression: str, navigate_url: str | None = None) -> Any:
        cdp_err: Exception | None = None
        if tab.ws_url:
            try:
                if navigate_url:
                    self._cdp_navigate_tab(tab.ws_url, navigate_url)
                    self._wait_for_dom_ready(tab.ws_url)
                out = self._cdp_eval_on_tab(tab.ws_url, expression)
                self.last_engine_used = "cdp"
                return out
            except Exception as exc:
                cdp_err = exc
                self._logger.debug("Primary CDP eval failed (%s); checking Playwright fallback.", exc)

        if self.is_playwright_installed():
            return self._playwright_eval(expression, navigate_url=navigate_url)

        if cdp_err is not None:
            raise RuntimeError(f"CDP DOM control failed: {cdp_err}") from cdp_err
        raise RuntimeError("Active Chrome tab does not expose a CDP debugger endpoint.")

    def _wait_for_dom_ready(self, ws_url: str, max_wait_s: float = 3.0) -> None:
        deadline = time.monotonic() + max_wait_s
        while time.monotonic() < deadline:
            try:
                state = self._cdp_eval_on_tab(ws_url, "document.readyState", timeout=1.5)
                if state in ("interactive", "complete"):
                    self._sleep(0.05)
                    return
            except Exception:
                pass
            self._sleep(0.05)

    def open_or_focus_site(self, domain_hints: tuple[str, ...], default_url: str) -> tuple[BrowserTabInfo, bool]:
        """Reuse an already-open tab matching any domain hint, or open a new tab fast.

        Returns (tab, opened_new).
        """
        if not self.is_cdp_available():
            raise RuntimeError(
                "Chrome DOM control isn't connected yet. Say 'open Chrome' first so you can pick your profile."
            )
        tabs = self.get_tabs()
        for tab in tabs:
            low_url = tab.url.lower()
            if any(hint in low_url for hint in domain_hints):
                try:
                    self._cdp_http_json(f"/json/activate/{tab.tab_id}", method="GET", timeout=2.0)
                except Exception:
                    pass
                self.active_tab_id = tab.tab_id
                return tab, False

        created = self.new_tab(url=default_url)
        if not created.get("ok"):
            raise RuntimeError(str(created.get("detail") or f"Could not open {default_url}."))
        return self._get_active_tab(), True

    # ------------------------------------------------------------------
    # Tab Discovery & Active Tab Resolution
    # ------------------------------------------------------------------

    def get_tabs(self) -> list[BrowserTabInfo]:
        raw_targets = self._cdp_http_json("/json/list", timeout=3.0)
        if not isinstance(raw_targets, list):
            return []
        tabs: list[BrowserTabInfo] = []
        for item in raw_targets:
            if not isinstance(item, dict):
                continue
            if item.get("type") != "page":
                continue
            url = str(item.get("url") or "")
            if url.startswith("devtools://") or url.startswith("chrome-extension://"):
                continue
            tid = str(item.get("id") or "")
            tabs.append(
                BrowserTabInfo(
                    tab_id=tid,
                    title=str(item.get("title") or "New Tab"),
                    url=url,
                    ws_url=str(item.get("webSocketDebuggerUrl") or ""),
                    active=(tid == self.active_tab_id),
                )
            )
        if tabs and not any(t.active for t in tabs):
            first = tabs[0]
            self.active_tab_id = first.tab_id
            tabs[0] = BrowserTabInfo(
                tab_id=first.tab_id,
                title=first.title,
                url=first.url,
                ws_url=first.ws_url,
                active=True,
            )
        return tabs

    def _get_active_tab(self) -> BrowserTabInfo:
        if not self.is_cdp_available():
            raise RuntimeError(
                "Chrome is not currently connected for DOM control. Say 'open Chrome' first so I can launch your chosen profile with DOM control enabled."
            )
        tabs = self.get_tabs()
        if not tabs:
            created = self.new_tab("https://html.duckduckgo.com/html/")
            if not created.get("ok"):
                raise RuntimeError("No open Chrome tabs found and could not open a new tab.")
            tabs = self.get_tabs()
        for t in tabs:
            if t.tab_id == self.active_tab_id:
                return t
        self.active_tab_id = tabs[0].tab_id
        return tabs[0]

    # ------------------------------------------------------------------
    # High-Level Browser Operations
    # ------------------------------------------------------------------

    def list_profiles_result(self) -> dict[str, Any]:
        profiles = self.discover_chrome_profiles()
        return {
            "source_type": "local_browser",
            "ok": True,
            "count": len(profiles),
            "profiles": [p.to_dict() for p in profiles],
            "active_profile": self.active_profile.to_dict() if self.active_profile else None,
            "cdp_connected": self.is_cdp_available(),
            "playwright_available": self.is_playwright_installed(),
        }

    def open_chrome(
        self,
        profile: str = "",
        url: str = "",
        search_query: str = "",
        engine: str = "fast",
    ) -> dict[str, Any]:
        """Always ask which Chrome profile to open unless specified (or only 1 exists), then attach CDP DOM control."""
        profiles = self.discover_chrome_profiles()
        requested = (profile or "").strip()

        selected: ChromeProfileInfo | None = None
        if requested:
            selected = self.match_profile(requested, profiles)
            if selected is None and profiles:
                choices = ", ".join(f"{i}. {p.label()}" for i, p in enumerate(profiles, start=1))
                return {
                    "source_type": "local_browser",
                    "ok": False,
                    "needs_clarification": True,
                    "clarification_kind": "chrome_profile",
                    "profiles": [p.to_dict() for p in profiles],
                    "deferred_url": url,
                    "deferred_search_query": search_query,
                    "deferred_engine": engine,
                    "detail": f"I couldn't match Chrome profile '{requested}'. Which profile should I open? {choices}",
                }
        elif len(profiles) > 1:
            choices = ", ".join(f"{i}. {p.label()}" for i, p in enumerate(profiles, start=1))
            return {
                "source_type": "local_browser",
                "ok": True,
                "needs_clarification": True,
                "clarification_kind": "chrome_profile",
                "profiles": [p.to_dict() for p in profiles],
                "deferred_url": url,
                "deferred_search_query": search_query,
                "deferred_engine": engine,
                "detail": f"Which Chrome profile would you like to open? {choices}",
            }
        elif len(profiles) == 1:
            selected = profiles[0]

        chrome_exe = self.find_chrome_executable()
        if not chrome_exe:
            return {
                "source_type": "local_browser",
                "ok": False,
                "opened": False,
                "cdp_connected": False,
                "detail": "Google Chrome was not found on this machine.",
            }

        profile_dir = selected.profile_dir if selected else (requested or "Default")
        profile_name = selected.label() if selected else profile_dir

        cdp_ready = self.is_cdp_available()
        launched_fresh = False
        used_managed_dir = False

        if not cdp_ready:
            try:
                self._launch_chrome_process(chrome_exe, profile_dir=profile_dir)
                launched_fresh = True
            except Exception as exc:
                return {
                    "source_type": "local_browser",
                    "ok": False,
                    "opened": False,
                    "cdp_connected": False,
                    "detail": f"Failed to launch Chrome: {exc}",
                }

            deadline = time.monotonic() + 4.5
            while time.monotonic() < deadline:
                if self.is_cdp_available():
                    cdp_ready = True
                    break
                self._sleep(0.35)

            # Chrome 136+ blocks --remote-debugging-port on the default User Data dir when another
            # non-debug Chrome window is already open. Fall back cleanly to a dedicated JARVIS Chrome
            # debug data dir if configured, otherwise report honestly.
            if not cdp_ready and self._managed_profile_dir is not None:
                try:
                    self._managed_profile_dir.mkdir(parents=True, exist_ok=True)
                    self._launch_chrome_process(
                        chrome_exe,
                        profile_dir=profile_dir,
                        user_data_dir=self._managed_profile_dir,
                    )
                    used_managed_dir = True
                    deadline2 = time.monotonic() + 4.0
                    while time.monotonic() < deadline2:
                        if self.is_cdp_available():
                            cdp_ready = True
                            break
                        self._sleep(0.35)
                except Exception:
                    pass
        else:
            # CDP already live: if user explicitly picked a different profile, launch that profile window too
            if selected and (self.active_profile is None or self.active_profile.profile_dir != selected.profile_dir):
                try:
                    self._launch_chrome_process(chrome_exe, profile_dir=profile_dir)
                    self._sleep(0.8)
                except Exception:
                    pass

        self.active_profile = selected or ChromeProfileInfo(profile_dir=profile_dir, display_name=profile_name)

        if not cdp_ready:
            return {
                "source_type": "local_browser",
                "ok": True,
                "opened": launched_fresh,
                "cdp_connected": False,
                "profile": self.active_profile.to_dict(),
                "detail": (
                    f"Opened Chrome with the {profile_name} profile, but Chrome did not open its local DOM debugging port (9222) "
                    "because another regular Chrome window is already running. Close existing Chrome windows and ask me to open Chrome again for full DOM control."
                ),
            }

        # Execute deferred search or URL immediately if requested together with "open Chrome"
        if search_query:
            search_res = self.search(query=search_query, new_tab=True, engine=engine)
            search_res["profile"] = self.active_profile.to_dict()
            search_res["opened_profile"] = profile_name
            return search_res

        if url:
            nav_res = self.new_tab(url=url)
            nav_res["profile"] = self.active_profile.to_dict()
            nav_res["opened_profile"] = profile_name
            return nav_res

        tabs = self.get_tabs()
        mode_note = " (isolated DOM session)" if used_managed_dir else ""
        return {
            "source_type": "local_browser",
            "ok": True,
            "opened": True,
            "cdp_connected": True,
            "engine": self.last_engine_used,
            "profile": self.active_profile.to_dict(),
            "tab_count": len(tabs),
            "detail": f"Opened Chrome with the {profile_name} profile{mode_note}. What would you like me to do?",
        }

    def list_tabs(self) -> dict[str, Any]:
        if not self.is_cdp_available():
            return {
                "source_type": "local_browser",
                "ok": False,
                "tabs": [],
                "detail": "Chrome DOM control is not connected. Say 'open Chrome' to start a controllable session.",
            }
        tabs = self.get_tabs()
        return {
            "source_type": "local_browser",
            "ok": True,
            "count": len(tabs),
            "active_tab_id": self.active_tab_id,
            "profile": self.active_profile.to_dict() if self.active_profile else None,
            "tabs": [t.to_dict() for t in tabs],
            "detail": f"Found {len(tabs)} open Chrome tab(s).",
        }

    def new_tab(self, url: str = "") -> dict[str, Any]:
        if not self.is_cdp_available():
            return {
                "source_type": "local_browser",
                "ok": False,
                "detail": "Chrome DOM control is not connected. Say 'open Chrome' first.",
            }
        target_url = ""
        if url.strip():
            valid, normalized, err = validate_browser_url(url)
            if not valid:
                return {"source_type": "local_browser", "ok": False, "detail": err}
            target_url = normalized

        path = f"/json/new?{urllib.parse.quote(target_url, safe='')}" if target_url else "/json/new"
        try:
            # Chrome 115+ prefers PUT for /json/new, with GET fallback
            try:
                created = self._cdp_http_json(path, method="PUT", timeout=4.0)
            except Exception:
                created = self._cdp_http_json(path, method="GET", timeout=4.0)
        except Exception as exc:
            return {"source_type": "local_browser", "ok": False, "detail": f"Could not open new tab: {exc}"}

        tid = str(created.get("id") or "")
        ws_url = str(created.get("webSocketDebuggerUrl") or "")
        if tid:
            self.active_tab_id = tid
            try:
                self._cdp_http_json(f"/json/activate/{tid}", method="GET", timeout=2.0)
            except Exception:
                pass

        tab = BrowserTabInfo(
            tab_id=tid,
            title=str(created.get("title") or "New Tab"),
            url=str(created.get("url") or target_url),
            ws_url=ws_url,
            active=True,
        )
        snapshot: dict[str, Any] = {}
        if target_url and ws_url:
            self._wait_for_dom_ready(ws_url, max_wait_s=5.0)
            try:
                snapshot = self._eval_with_fallback(tab, _DOM_SNAPSHOT_JS) or {}
                self.last_snapshot = snapshot
            except Exception:
                snapshot = {}

        title = str(snapshot.get("title") or tab.title or target_url or "New Tab")
        final_url = str(snapshot.get("url") or tab.url or target_url)
        return {
            "source_type": "local_browser",
            "ok": True,
            "tab_id": tid,
            "title": title,
            "url": final_url,
            "engine": self.last_engine_used,
            "elements_count": len(snapshot.get("elements") or []),
            "excerpt": str(snapshot.get("text") or "")[:900],
            "detail": f"Opened a new tab ({title})." if target_url else "Opened a new Chrome tab.",
        }

    def switch_tab(self, target: str) -> dict[str, Any]:
        if not self.is_cdp_available():
            return {"source_type": "local_browser", "ok": False, "detail": "Chrome DOM control is not connected."}
        tabs = self.get_tabs()
        if not tabs:
            return {"source_type": "local_browser", "ok": False, "detail": "No open Chrome tabs found."}

        cleaned = (target or "").strip()
        chosen: BrowserTabInfo | None = None
        m_num = re.match(r"^(?:tab\s+|#)?(\d+)$", cleaned, re.I)
        if m_num:
            idx = int(m_num.group(1))
            if 1 <= idx <= len(tabs):
                chosen = tabs[idx - 1]
        if chosen is None and cleaned:
            low = cleaned.lower()
            for t in tabs:
                if low in t.title.lower() or low in t.url.lower() or low == t.tab_id.lower():
                    chosen = t
                    break
        if chosen is None:
            return {
                "source_type": "local_browser",
                "ok": False,
                "tabs": [t.to_dict() for t in tabs],
                "detail": f"Could not find an open tab matching '{cleaned}'.",
            }

        try:
            self._cdp_http_json(f"/json/activate/{chosen.tab_id}", method="GET", timeout=3.0)
        except Exception:
            pass
        self.active_tab_id = chosen.tab_id
        return {
            "source_type": "local_browser",
            "ok": True,
            "tab": chosen.to_dict(),
            "detail": f"Switched to tab '{chosen.title}'.",
        }

    def close_tab(self, target: str = "") -> dict[str, Any]:
        if not self.is_cdp_available():
            return {"source_type": "local_browser", "ok": False, "detail": "Chrome DOM control is not connected."}
        tabs = self.get_tabs()
        if not tabs:
            return {"source_type": "local_browser", "ok": False, "detail": "No open Chrome tabs to close."}

        chosen: BrowserTabInfo | None = None
        cleaned = (target or "").strip()
        if not cleaned or cleaned.lower() in ("current", "this", "active"):
            chosen = next((t for t in tabs if t.tab_id == self.active_tab_id), tabs[0])
        else:
            m_num = re.match(r"^(?:tab\s+|#)?(\d+)$", cleaned, re.I)
            if m_num:
                idx = int(m_num.group(1))
                if 1 <= idx <= len(tabs):
                    chosen = tabs[idx - 1]
            if chosen is None:
                low = cleaned.lower()
                chosen = next((t for t in tabs if low in t.title.lower() or low in t.url.lower()), None)

        if chosen is None:
            return {"source_type": "local_browser", "ok": False, "detail": f"No tab matched '{cleaned}'."}

        try:
            self._cdp_http_json(f"/json/close/{chosen.tab_id}", method="GET", timeout=3.0)
        except Exception as exc:
            return {"source_type": "local_browser", "ok": False, "detail": f"Could not close tab: {exc}"}

        self.invalidate_snapshot_cache(chosen.tab_id)
        if chosen.ws_url:
            with self._ws_lock:
                self._drop_pooled_ws(chosen.ws_url)

        if self.active_tab_id == chosen.tab_id:
            remaining = [t for t in tabs if t.tab_id != chosen.tab_id]
            self.active_tab_id = remaining[0].tab_id if remaining else None

        return {
            "source_type": "local_browser",
            "ok": True,
            "closed_tab": chosen.to_dict(),
            "detail": f"Closed tab '{chosen.title}'.",
        }

    def search(self, query: str, new_tab: bool = False, engine: str = "fast") -> dict[str, Any]:
        clean_q = (query or "").strip()
        if not clean_q:
            return {"source_type": "local_browser", "ok": False, "detail": "Search query cannot be empty."}
        if not self.is_cdp_available():
            return {
                "source_type": "local_browser",
                "ok": False,
                "detail": "Chrome DOM control is not connected yet. Say 'open Chrome' first so you can pick your profile.",
            }

        search_url, engine_label = build_search_url(clean_q, engine=engine)
        if new_tab:
            created = self.new_tab(url=search_url)
            if not created.get("ok"):
                return created
            snap = self.last_snapshot or {}
            if not snap:
                read_res = self.read_page()
                snap = read_res if read_res.get("ok") else {}
        else:
            tab = self._get_active_tab()
            try:
                snap = self._eval_with_fallback(tab, _DOM_SNAPSHOT_JS, navigate_url=search_url) or {}
                self.last_snapshot = snap
            except Exception as exc:
                return {"source_type": "local_browser", "ok": False, "detail": f"Browser search failed: {exc}"}

        elements = snap.get("elements") or []
        top_links = [
            {"index": el.get("index"), "text": el.get("text"), "href": el.get("href")}
            for el in elements
            if el.get("tag") == "a" and el.get("href", "").startswith("http") and el.get("text")
        ][:8]

        return {
            "source_type": "local_browser",
            "ok": True,
            "query": clean_q,
            "engine": engine_label,
            "dom_backend": self.last_engine_used,
            "new_tab": bool(new_tab),
            "title": str(snap.get("title") or clean_q),
            "url": str(snap.get("url") or search_url),
            "top_links": top_links,
            "elements": elements[:15],
            "text": str(snap.get("text") or "")[:2400],
            "detail": (
                f"Searched for '{clean_q}' in a {'new' if new_tab else 'current'} Chrome tab via {engine_label}."
            ),
        }

    def read_page(self, question: str = "", check_term: str = "", use_cache: bool = True) -> dict[str, Any]:
        try:
            tab = self._get_active_tab()
            cached = self._snapshot_cache.get(tab.tab_id) if use_cache else None
            if cached and (time.monotonic() - cached[0]) <= self._snapshot_ttl_seconds:
                snap = dict(cached[1])
                cache_hit = True
            else:
                snap = self._eval_with_fallback(tab, _DOM_SNAPSHOT_JS) or {}
                self._snapshot_cache[tab.tab_id] = (time.monotonic(), dict(snap))
                cache_hit = False
        except Exception as exc:
            return {"source_type": "local_browser", "ok": False, "detail": str(exc)}

        self.last_snapshot = snap
        text = str(snap.get("text") or "")
        headings = snap.get("headings") or []
        elements = snap.get("elements") or []

        matches: list[str] = []
        found_term: bool | None = None
        probe = (check_term or "").strip()
        if probe:
            low_probe = probe.lower()
            matching_lines = [ln for ln in text.splitlines() if low_probe in ln.lower()][:6]
            found_term = bool(matching_lines) or (low_probe in str(snap.get("title") or "").lower())
            matches = matching_lines

        focused_excerpt = rank_relevant_chunks(text, question or probe, max_chars=1200) if (question or probe) else text[:1200]

        return {
            "source_type": "local_browser",
            "ok": True,
            "cached": cache_hit,
            "dom_backend": self.last_engine_used,
            "title": str(snap.get("title") or tab.title),
            "url": str(snap.get("url") or tab.url),
            "headings": headings,
            "text": text,
            "focused_excerpt": focused_excerpt,
            "truncated": bool(snap.get("truncated", False)),
            "elements": elements[:20],
            "question": question.strip(),
            "check_term": probe,
            "found_on_page": found_term,
            "matching_lines": matches,
            "detail": f"Read live DOM from '{snap.get('title') or tab.title}'.",
        }

    def click(self, target: str) -> dict[str, Any]:
        cleaned = (target or "").strip()
        if not cleaned:
            return {"source_type": "local_browser", "ok": False, "detail": "Specify which button, link, or element number to click."}
        try:
            tab = self._get_active_tab()
        except Exception as exc:
            return {"source_type": "local_browser", "ok": False, "detail": str(exc)}

        # Ensure DOM element index exists before clicking by index or label
        if not self.last_snapshot:
            try:
                self.last_snapshot = self._eval_with_fallback(tab, _DOM_SNAPSHOT_JS) or {}
            except Exception:
                pass

        idx_match = re.match(r"^(?:#|element\s+|link\s+|result\s+|button\s+)?(\d+)$", cleaned, re.I)
        target_index = int(idx_match.group(1)) if idx_match else 0
        # Support ordinal shortcuts ("first link", "second result", "third")
        ordinals = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5}
        if not target_index:
            m_ord = re.match(r"^(?:the\s+)?(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th)(?:\s+(?:link|result|item|button))?$", cleaned, re.I)
            if m_ord:
                ord_n = ordinals[m_ord.group(1).lower()]
                links = [el for el in (self.last_snapshot.get("elements") or []) if el.get("tag") == "a" and el.get("href", "").startswith("http")]
                if 1 <= ord_n <= len(links):
                    target_index = int(links[ord_n - 1]["index"])
                else:
                    target_index = ord_n

        payload_json = json.dumps({"index": target_index, "query": cleaned})
        click_js = f"""
(() => {{
  const req = {payload_json};
  const clean = (s) => String(s || "").replace(/\\s+/g, " ").trim();
  let el = null;
  if (req.index > 0) {{
    el = document.querySelector(`[data-jarvis-idx="${{req.index}}"]`);
  }}
  if (!el) {{
    const q = clean(req.query).toLowerCase();
    const nodes = Array.from(document.querySelectorAll("a[href], button, input[type='submit'], input[type='button'], [role='button'], [role='link']"));
    let best = null;
    let bestScore = 0;
    for (const n of nodes) {{
      const r = n.getBoundingClientRect();
      if (r.width <= 1 || r.height <= 1) continue;
      const label = clean(n.innerText || n.getAttribute("aria-label") || n.getAttribute("title") || n.value || "").toLowerCase();
      if (!label) continue;
      let score = 0;
      if (label === q) score = 100;
      else if (label.startsWith(q)) score = 75;
      else if (label.includes(q)) score = 50;
      else {{
        const words = q.split(/\\s+/).filter((w) => w.length >= 2);
        const hits = words.filter((w) => label.includes(w)).length;
        if (words.length > 0 && hits === words.length) score = 40;
      }}
      if (score > bestScore) {{
        bestScore = score;
        best = n;
      }}
    }}
    el = best;
  }}
  if (!el) {{
    return {{ clicked: false, reason: "Element not found on current page." }};
  }}
  el.scrollIntoView({{ block: "center", behavior: "instant" }});
  const label = clean(el.innerText || el.getAttribute("aria-label") || el.getAttribute("title") || el.tagName);
  const href = el.tagName === "A" ? String(el.href || "") : "";
  el.click();
  return {{ clicked: true, label: label.slice(0, 120), tag: el.tagName.toLowerCase(), href }};
}})()
"""
        try:
            click_res = self._eval_with_fallback(tab, click_js) or {}
        except Exception as exc:
            return {"source_type": "local_browser", "ok": False, "detail": f"Could not click '{cleaned}': {exc}"}

        if not click_res.get("clicked"):
            return {
                "source_type": "local_browser",
                "ok": False,
                "detail": str(click_res.get("reason") or f"Could not find '{cleaned}' on the current page."),
            }

        self.invalidate_snapshot_cache(tab.tab_id)
        self._sleep(0.15)
        if tab.ws_url:
            self._wait_for_dom_ready(tab.ws_url, max_wait_s=2.5)
        try:
            snap = self._eval_with_fallback(tab, _DOM_SNAPSHOT_JS) or {}
            self.last_snapshot = snap
            self._snapshot_cache[tab.tab_id] = (time.monotonic(), dict(snap))
        except Exception:
            snap = {}

        clicked_label = str(click_res.get("label") or cleaned)
        return {
            "source_type": "local_browser",
            "ok": True,
            "dom_backend": self.last_engine_used,
            "clicked_label": clicked_label,
            "title": str(snap.get("title") or tab.title),
            "url": str(snap.get("url") or click_res.get("href") or tab.url),
            "excerpt": str(snap.get("text") or "")[:1200],
            "detail": f"Clicked '{clicked_label}'. Now on '{snap.get('title') or tab.title}'.",
        }

    def type_text(
        self,
        text: str,
        target: str = "",
        submit: bool = False,
        allow_sensitive: bool = False,
    ) -> dict[str, Any]:
        if not text:
            return {"source_type": "local_browser", "ok": False, "detail": "Text to type cannot be empty."}
        try:
            tab = self._get_active_tab()
        except Exception as exc:
            return {"source_type": "local_browser", "ok": False, "detail": str(exc)}

        idx_match = re.match(r"^(?:#|field\s+|input\s+)?(\d+)$", (target or "").strip(), re.I)
        target_index = int(idx_match.group(1)) if idx_match else 0

        payload_json = json.dumps(
            {
                "text": text,
                "target": (target or "").strip(),
                "index": target_index,
                "submit": bool(submit),
                "allow_sensitive": bool(allow_sensitive),
            }
        )
        type_js = f"""
(() => {{
  const req = {payload_json};
  const clean = (s) => String(s || "").replace(/\\s+/g, " ").trim();
  const sensitiveRe = /(password|passwd|passcode|pin|cvv|cvc|card[\\s_-]?number|credit[\\s_-]?card|ssn|otp|2fa)/i;
  let el = null;
  if (req.index > 0) {{
    el = document.querySelector(`[data-jarvis-idx="${{req.index}}"]`);
  }}
  const candidates = Array.from(document.querySelectorAll("input, textarea, [contenteditable='true'], [role='textbox'], [role='searchbox']"))
    .filter((n) => {{
      const r = n.getBoundingClientRect();
      if (r.width <= 1 || r.height <= 1) return false;
      const t = (n.getAttribute("type") || "text").toLowerCase();
      return !["hidden", "submit", "button", "checkbox", "radio", "file"].includes(t);
    }});

  if (!el && req.target) {{
    const q = req.target.toLowerCase();
    for (const n of candidates) {{
      const meta = clean([n.getAttribute("aria-label"), n.getAttribute("placeholder"), n.getAttribute("name"), n.id, n.getAttribute("title")].join(" ")).toLowerCase();
      if (meta.includes(q)) {{ el = n; break; }}
    }}
  }}
  if (!el && document.activeElement && candidates.includes(document.activeElement)) {{
    el = document.activeElement;
  }}
  if (!el && candidates.length > 0) {{
    // Prefer search inputs when no field name was given
    el = candidates.find((n) => (n.getAttribute("type") || "").toLowerCase() === "search" || /search|query/i.test((n.getAttribute("name") || "") + " " + (n.getAttribute("aria-label") || "") + " " + (n.getAttribute("placeholder") || ""))) || candidates[0];
  }}
  if (!el) {{
    return {{ typed: false, reason: "No visible text input field was found on the current page." }};
  }}

  const fieldType = (el.getAttribute("type") || "").toLowerCase();
  const fieldMeta = clean([fieldType, el.getAttribute("name"), el.getAttribute("aria-label"), el.getAttribute("placeholder"), el.id].join(" "));
  if (!req.allow_sensitive && (fieldType === "password" || sensitiveRe.test(fieldMeta))) {{
    return {{ typed: false, blocked_sensitive: true, field_label: fieldMeta.slice(0, 80), reason: "Blocked typing into a sensitive password or payment field without explicit confirmation." }};
  }}

  el.scrollIntoView({{ block: "center", behavior: "instant" }});
  el.focus();
  if (el.isContentEditable) {{
    el.textContent = req.text;
  }} else {{
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
    if (setter) setter.call(el, req.text);
    else el.value = req.text;
  }}
  el.dispatchEvent(new Event("input", {{ bubbles: true }}));
  el.dispatchEvent(new Event("change", {{ bubbles: true }}));

  let submitted = false;
  if (req.submit) {{
    el.dispatchEvent(new KeyboardEvent("keydown", {{ key: "Enter", code: "Enter", keyCode: 13, bubbles: true }}));
    el.dispatchEvent(new KeyboardEvent("keyup", {{ key: "Enter", code: "Enter", keyCode: 13, bubbles: true }}));
    if (el.form && typeof el.form.requestSubmit === "function") {{
      el.form.requestSubmit();
      submitted = true;
    }} else if (el.form) {{
      el.form.submit();
      submitted = true;
    }}
  }}
  return {{
    typed: true,
    submitted,
    field_label: clean(el.getAttribute("aria-label") || el.getAttribute("placeholder") || el.getAttribute("name") || el.tagName).slice(0, 80),
  }};
}})()
"""
        try:
            res = self._eval_with_fallback(tab, type_js) or {}
        except Exception as exc:
            return {"source_type": "local_browser", "ok": False, "detail": f"Could not type into page: {exc}"}

        if res.get("blocked_sensitive"):
            return {
                "source_type": "local_browser",
                "ok": False,
                "blocked_sensitive": True,
                "detail": str(res.get("reason") or "Blocked typing into a sensitive field."),
            }
        if not res.get("typed"):
            return {
                "source_type": "local_browser",
                "ok": False,
                "detail": str(res.get("reason") or "Could not locate input field."),
            }

        self.invalidate_snapshot_cache(tab.tab_id)
        snap: dict[str, Any] = {}
        if submit:
            self._sleep(0.15)
            if tab.ws_url:
                self._wait_for_dom_ready(tab.ws_url, max_wait_s=2.5)
            try:
                snap = self._eval_with_fallback(tab, _DOM_SNAPSHOT_JS) or {}
                self.last_snapshot = snap
                self._snapshot_cache[tab.tab_id] = (time.monotonic(), dict(snap))
            except Exception:
                snap = {}

        field_label = str(res.get("field_label") or target or "input field")
        sub_note = " and submitted" if submit else ""
        return {
            "source_type": "local_browser",
            "ok": True,
            "dom_backend": self.last_engine_used,
            "field_label": field_label,
            "submitted": bool(submit),
            "title": str(snap.get("title") or tab.title),
            "url": str(snap.get("url") or tab.url),
            "excerpt": str(snap.get("text") or "")[:1000] if snap else "",
            "detail": f"Typed into '{field_label}'{sub_note}.",
        }

    def scroll(self, direction: str = "down", amount: int = 650) -> dict[str, Any]:
        dir_low = (direction or "down").strip().lower()
        amt = max(100, min(4000, int(amount)))
        try:
            tab = self._get_active_tab()
        except Exception as exc:
            return {"source_type": "local_browser", "ok": False, "detail": str(exc)}

        if dir_low == "top":
            js = "(() => { window.scrollTo({ top: 0, behavior: 'instant' }); return { scroll_y: Math.round(window.scrollY) }; })()"
        elif dir_low == "bottom":
            js = "(() => { window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }); return { scroll_y: Math.round(window.scrollY) }; })()"
        elif dir_low == "up":
            js = f"(() => {{ window.scrollBy({{ top: -{amt}, behavior: 'instant' }}); return {{ scroll_y: Math.round(window.scrollY) }}; }})()"
        else:
            js = f"(() => {{ window.scrollBy({{ top: {amt}, behavior: 'instant' }}); return {{ scroll_y: Math.round(window.scrollY) }}; }})()"

        self.invalidate_snapshot_cache(tab.tab_id)
        try:
            pos = self._eval_with_fallback(tab, js) or {}
            snap = self._eval_with_fallback(tab, _DOM_SNAPSHOT_JS) or {}
            self.last_snapshot = snap
            self._snapshot_cache[tab.tab_id] = (time.monotonic(), dict(snap))
        except Exception as exc:
            return {"source_type": "local_browser", "ok": False, "detail": f"Could not scroll page: {exc}"}

        return {
            "source_type": "local_browser",
            "ok": True,
            "direction": dir_low,
            "scroll_y": pos.get("scroll_y", snap.get("scroll_y", 0)),
            "scroll_height": snap.get("scroll_height", 0),
            "title": str(snap.get("title") or tab.title),
            "detail": f"Scrolled {dir_low} on '{snap.get('title') or tab.title}'.",
        }
