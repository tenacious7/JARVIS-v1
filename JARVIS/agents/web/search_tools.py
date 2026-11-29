"""Real optional online web search and safe webpage content extraction tools.

Capabilities:
- `web_search`: Queries real public search providers (DuckDuckGo HTML organic search,
  with fallback to DuckDuckGo Lite, Wikipedia OpenSearch/API, and DuckDuckGo Instant Answer)
  returning genuine titles, clean decoded URLs, snippets, and source domains.
- `fetch_webpage`: Retrieves and extracts clean readable text from a public http/https
  webpage (strictly distinct from `open_website`, which opens the URL in the user's browser).
  Enforces strict outbound URL/IP validation (blocks loopback, private LAN, link-local,
  and cloud metadata targets across redirects) and response size limits.

Core JARVIS remains 100% offline-capable when online tools are disabled or unreachable.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from html.parser import HTMLParser
from typing import Any

from agents import BaseAgentPlugin
from agents.web.chrome_dom_controller import rank_relevant_chunks
from mcp.tool_registry import ToolDefinition
from security.permission_manager import PermissionTier

try:
    import httpx  # type: ignore
except ImportError:
    httpx = None  # type: ignore

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_MAX_WEBPAGE_BYTES = 160 * 1024  # 160 KB cap for fast streaming RAG extraction
_MAX_EXTRACTED_CHARS = 6000
_MAX_REDIRECTS = 4
_CACHE_TTL_SECONDS = 120.0
_WS_RE = re.compile(r"\s+")


# ------------------------------------------------------------------
# Outbound URL / SSRF Guard
# ------------------------------------------------------------------


def validate_public_http_url(raw_url: str, resolve_dns: bool = True) -> tuple[bool, str, str]:
    """Validate an http(s) URL and ensure it does not target loopback, private, or metadata hosts.

    Returns (is_valid, normalized_url, error_message).
    """
    cleaned = (raw_url or "").strip()
    if not cleaned:
        return False, "", "URL cannot be empty."
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        return False, "", "URL contains illegal control characters."

    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme.lower() not in ("http", "https"):
        return False, "", f"Blocked unsupported URL scheme '{parsed.scheme or 'none'}'. Only http:// and https:// are allowed."
    if not parsed.hostname:
        return False, "", "URL is missing a valid hostname."
    if parsed.username or parsed.password:
        return False, "", "Embedded credentials in URLs are not permitted."

    host = parsed.hostname.lower().strip(".")
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local") or host.endswith(".internal"):
        return False, "", f"Blocked local/internal host '{host}'."

    # Check literal IP addresses first
    try:
        ip_obj = ipaddress.ip_address(host)
        if _is_disallowed_ip(ip_obj):
            return False, "", f"Blocked private, loopback, or reserved IP address '{host}'."
        return True, cleaned, ""
    except ValueError:
        pass

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
            if not infos:
                return False, "", f"Could not resolve hostname '{host}'."
            for info in infos:
                addr_str = info[4][0]
                ip_obj = ipaddress.ip_address(addr_str)
                if _is_disallowed_ip(ip_obj):
                    return False, "", f"Hostname '{host}' resolved to a blocked local/private IP address."
        except socket.gaierror as exc:
            return False, "", f"DNS lookup failed for '{host}': {exc}"
        except ValueError:
            return False, "", f"Invalid resolved address for '{host}'."

    return True, cleaned, ""


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


# ------------------------------------------------------------------
# Lightweight Stdlib HTML Parsers (Zero Extra Dependencies)
# ------------------------------------------------------------------


def _decode_ddg_url(href: str) -> str:
    raw = (href or "").strip()
    if raw.startswith("//"):
        raw = "https:" + raw
    parsed = urllib.parse.urlparse(raw)
    if "duckduckgo.com" in (parsed.netloc or "").lower() and parsed.path.startswith("/l/"):
        qs = urllib.parse.parse_qs(parsed.query)
        uddg = qs.get("uddg")
        if uddg and uddg[0]:
            return urllib.parse.unquote(uddg[0])
    return raw


class _DuckDuckGoHTMLParser(HTMLParser):
    """Extracts organic titles, URLs, and snippets from DuckDuckGo HTML/Lite pages."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.results: list[dict[str, str]] = []
        self._in_title_link = False
        self._in_snippet = False
        self._current_title: list[str] = []
        self._current_url: str = ""
        self._current_snippet: list[str] = []
        self._pending_item: dict[str, str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        cls = attr_map.get("class", "")
        classes = set(cls.split())

        if tag == "a" and ("result__a" in classes or "result-link" in classes):
            self._flush_pending()
            self._in_title_link = True
            self._current_title = []
            self._current_url = _decode_ddg_url(attr_map.get("href", ""))
        elif tag in ("a", "div", "td", "span") and ("result__snippet" in classes or "result-snippet" in classes):
            self._in_snippet = True
            self._current_snippet = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_title_link:
            self._in_title_link = False
            title = _WS_RE.sub(" ", "".join(self._current_title)).strip()
            url = self._current_url.strip()
            if title and url.startswith(("http://", "https://")):
                source = urllib.parse.urlparse(url).netloc.lower().removeprefix("www.")
                self._pending_item = {
                    "title": title,
                    "url": url,
                    "snippet": "",
                    "source": source,
                }
        elif self._in_snippet and tag in ("a", "div", "td", "span"):
            self._in_snippet = False
            snippet = _WS_RE.sub(" ", "".join(self._current_snippet)).strip()
            if self._pending_item is not None and snippet:
                self._pending_item["snippet"] = snippet
                self._flush_pending()

    def handle_data(self, data: str) -> None:
        if self._in_title_link:
            self._current_title.append(data)
        elif self._in_snippet:
            self._current_snippet.append(data)

    def _flush_pending(self) -> None:
        if self._pending_item is not None:
            self.results.append(self._pending_item)
            self._pending_item = None

    def finalize(self) -> list[dict[str, str]]:
        self._flush_pending()
        return self.results


class _WebpageTextExtractor(HTMLParser):
    """Extracts clean title and readable body text from an HTML page, skipping scripts/styles."""

    _SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "iframe", "template", "head"})
    _BLOCK_TAGS = frozenset({"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "article", "section"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._in_title = False
        self._title_parts: list[str] = []
        self._text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "title":
            self._in_title = True
        if t in self._SKIP_TAGS and t != "head":
            self._skip_depth += 1
        elif t in self._BLOCK_TAGS and self._skip_depth == 0:
            self._text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self._in_title = False
        if t in self._SKIP_TAGS and t != "head" and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t in self._BLOCK_TAGS and self._skip_depth == 0:
            self._text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
        elif self._skip_depth == 0:
            stripped = data.strip()
            if stripped:
                self._text_parts.append(stripped + " ")

    def result(self) -> tuple[str, str]:
        title = _WS_RE.sub(" ", "".join(self._title_parts)).strip()
        raw_text = "".join(self._text_parts)
        lines = [_WS_RE.sub(" ", ln).strip() for ln in raw_text.splitlines()]
        clean_lines = [ln for ln in lines if ln]
        return title, "\n".join(clean_lines)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Prevents urllib from silently following redirects before SSRF validation."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        return None


# ------------------------------------------------------------------
# Web Search & Webpage Extraction Plugin
# ------------------------------------------------------------------


class WebSearchAgentPlugin(BaseAgentPlugin):
    """Provides genuine multi-provider web search and safe webpage content extraction."""

    domain = "web"

    def __init__(self, enabled: bool = True, timeout_seconds: float = 3.5) -> None:
        self.enabled = enabled
        self.timeout_seconds = timeout_seconds
        self._http_client: Any = (
            httpx.Client(
                timeout=timeout_seconds,
                headers={"User-Agent": _USER_AGENT, "Accept-Language": "en-US,en;q=0.9"},
                follow_redirects=False,
            )
            if httpx is not None
            else None
        )
        self._race_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="jarvis-rag")
        self._cache_lock = threading.Lock()
        self._search_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._page_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def close(self) -> None:
        if self._http_client is not None:
            try:
                self._http_client.close()
            except Exception:
                pass
            self._http_client = None
        try:
            self._race_pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        with self._cache_lock:
            self._search_cache.clear()
            self._page_cache.clear()

    def get_tools(self) -> list[ToolDefinition]:
        return [
            ToolDefinition(
                name="web_search",
                description=(
                    "Search the public web via real search providers (DuckDuckGo HTML/Lite and Wikipedia) "
                    "and return genuine titles, URLs, snippets, and source domains. "
                    "Use this for searching the web; use open_website to open a URL in a browser, "
                    "and fetch_webpage to read the actual text of a specific URL."
                ),
                parameters={
                    "query": {"type": "string", "required": True, "description": "Search query."},
                    "max_results": {"type": "integer", "required": False, "description": "Maximum results to return (1-8, default 5)."},
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="web",
                handler=self.tool_web_search,
            ),
            ToolDefinition(
                name="fetch_webpage",
                description=(
                    "Fetch and extract readable text content from a specific public http:// or https:// webpage. "
                    "Use this when the user asks to read, summarize, or extract information from a URL."
                ),
                parameters={
                    "url": {"type": "string", "required": True, "description": "Public http:// or https:// webpage URL."},
                    "max_chars": {"type": "integer", "required": False, "description": "Maximum extracted text characters (500-6000)."},
                    "question": {"type": "string", "required": False, "description": "Optional question to extract only the most relevant page paragraphs."},
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="web",
                handler=self.tool_fetch_webpage,
            ),
        ]

    # ------------------------------------------------------------------
    # Low-level HTTP Helper (Reuses httpx.Client or falls back to urllib)
    # ------------------------------------------------------------------

    def _http_request(
        self,
        method: str,
        url: str,
        *,
        data: dict[str, str] | None = None,
        max_bytes: int = _MAX_WEBPAGE_BYTES,
    ) -> tuple[int, dict[str, str], bytes]:
        headers = {
            "User-Agent": _USER_AGENT,
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        if self._http_client is not None:
            with self._http_client.stream(
                method,
                url,
                data=data,
                headers=headers,
                timeout=self.timeout_seconds,
            ) as resp:
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        chunks.append(chunk[: max(0, max_bytes - (total - len(chunk)))])
                        break
                    chunks.append(chunk)
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status_code, resp_headers, b"".join(chunks)

        encoded_body = urllib.parse.urlencode(data).encode("utf-8") if data else None
        if encoded_body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=encoded_body, headers=headers, method=method)
        opener = urllib.request.build_opener(_NoRedirectHandler())
        try:
            with opener.open(req, timeout=self.timeout_seconds) as resp:
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, resp_headers, resp.read(max_bytes)
        except urllib.error.HTTPError as http_err:
            resp_headers = {k.lower(): v for k, v in (http_err.headers.items() if http_err.headers else [])}
            body = http_err.read(max_bytes) if http_err.fp else b""
            return http_err.code, resp_headers, body

    # ------------------------------------------------------------------
    # Provider Implementations for web_search
    # ------------------------------------------------------------------

    def _search_duckduckgo_html(self, query: str, max_results: int) -> tuple[list[dict[str, str]], str | None]:
        try:
            status, _headers, raw = self._http_request(
                "POST",
                "https://html.duckduckgo.com/html/",
                data={"q": query, "kl": "us-en"},
                max_bytes=256 * 1024,
            )
            if status in (202, 429):
                return [], f"DuckDuckGo HTML rate-limited (HTTP {status})"
            if status >= 400:
                return [], f"DuckDuckGo HTML HTTP {status}"
            parser = _DuckDuckGoHTMLParser()
            parser.feed(raw.decode("utf-8", errors="replace"))
            results = parser.finalize()[:max_results]
            return results, None
        except Exception as exc:
            return [], f"DuckDuckGo HTML error: {exc}"

    def _search_duckduckgo_lite(self, query: str, max_results: int) -> tuple[list[dict[str, str]], str | None]:
        try:
            status, _headers, raw = self._http_request(
                "POST",
                "https://lite.duckduckgo.com/lite/",
                data={"q": query},
                max_bytes=256 * 1024,
            )
            if status in (202, 429):
                return [], f"DuckDuckGo Lite rate-limited (HTTP {status})"
            if status >= 400:
                return [], f"DuckDuckGo Lite HTTP {status}"
            parser = _DuckDuckGoHTMLParser()
            parser.feed(raw.decode("utf-8", errors="replace"))
            results = parser.finalize()[:max_results]
            return results, None
        except Exception as exc:
            return [], f"DuckDuckGo Lite error: {exc}"

    def _search_wikipedia(self, query: str, max_results: int) -> tuple[list[dict[str, str]], str | None]:
        try:
            params = urllib.parse.urlencode(
                {
                    "action": "query",
                    "list": "search",
                    "srsearch": query,
                    "srlimit": str(max_results),
                    "format": "json",
                    "utf8": "1",
                }
            )
            status, _headers, raw = self._http_request(
                "GET",
                f"https://en.wikipedia.org/w/api.php?{params}",
                max_bytes=128 * 1024,
            )
            if status != 200:
                return [], f"Wikipedia API HTTP {status}"
            data = json.loads(raw.decode("utf-8", errors="replace"))
            items = data.get("query", {}).get("search", [])
            results: list[dict[str, str]] = []
            for entry in items[:max_results]:
                title = str(entry.get("title") or "").strip()
                if not title:
                    continue
                snippet_html = str(entry.get("snippet") or "")
                snippet = _WS_RE.sub(" ", re.sub(r"<[^>]+>", "", snippet_html)).strip()
                slug = urllib.parse.quote(title.replace(" ", "_"))
                results.append(
                    {
                        "title": title,
                        "url": f"https://en.wikipedia.org/wiki/{slug}",
                        "snippet": snippet,
                        "source": "en.wikipedia.org",
                    }
                )
            return results, None
        except Exception as exc:
            return [], f"Wikipedia search error: {exc}"

    def _search_duckduckgo_instant(self, query: str, max_results: int) -> tuple[list[dict[str, str]], str | None]:
        try:
            encoded = urllib.parse.urlencode(
                {"q": query, "format": "json", "no_html": "1", "skip_disambig": "1"}
            )
            status, _headers, raw = self._http_request(
                "GET",
                f"https://api.duckduckgo.com/?{encoded}",
                max_bytes=128 * 1024,
            )
            if status >= 400:
                return [], f"DuckDuckGo Instant API HTTP {status}"
            data = json.loads(raw.decode("utf-8", errors="replace"))
            results: list[dict[str, str]] = []
            abstract = str(data.get("AbstractText") or "").strip()
            abstract_url = str(data.get("AbstractURL") or "").strip()
            heading = str(data.get("Heading") or query).strip()
            if abstract and abstract_url.startswith(("http://", "https://")):
                results.append(
                    {
                        "title": heading,
                        "url": abstract_url,
                        "snippet": abstract,
                        "source": urllib.parse.urlparse(abstract_url).netloc.lower().removeprefix("www."),
                    }
                )
            for item in data.get("RelatedTopics", []):
                if len(results) >= max_results:
                    break
                if isinstance(item, dict) and item.get("Text") and item.get("FirstURL"):
                    u = str(item["FirstURL"])
                    if u.startswith(("http://", "https://")):
                        text = str(item["Text"])
                        title_part = text.split(" - ", 1)[0][:100]
                        results.append(
                            {
                                "title": title_part,
                                "url": u,
                                "snippet": text,
                                "source": urllib.parse.urlparse(u).netloc.lower().removeprefix("www."),
                            }
                        )
            return results, None
        except Exception as exc:
            return [], f"DuckDuckGo Instant API error: {exc}"

    # ------------------------------------------------------------------
    # Tool Handlers
    # ------------------------------------------------------------------

    def tool_web_search(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args["query"]).strip()
        if not query:
            raise ValueError("Search query cannot be empty.")
        max_results = max(1, min(8, int(args.get("max_results", 5))))

        if not self.enabled:
            return {
                "source_type": "online_search",
                "available": False,
                "found": False,
                "query": query,
                "results": [],
                "detail": "Online search is currently disabled in Jarvis settings.",
            }

        cache_key = f"{query.lower()}::{max_results}"
        now = time.monotonic()
        with self._cache_lock:
            cached_entry = self._search_cache.get(cache_key)
            if cached_entry and (now - cached_entry[0]) <= _CACHE_TTL_SECONDS:
                hit = dict(cached_entry[1])
                hit["cached"] = True
                return hit

        provider_errors: list[str] = []
        primary_providers = (
            ("duckduckgo_html", self._search_duckduckgo_html),
            ("duckduckgo_lite", self._search_duckduckgo_lite),
            ("wikipedia", self._search_wikipedia),
        )

        # Race top 3 search providers concurrently and return as soon as the fastest valid result arrives
        futures = {
            self._race_pool.submit(fn, query, max_results): name
            for name, fn in primary_providers
        }
        pending = set(futures.keys())
        while pending:
            done, pending = wait(pending, timeout=self.timeout_seconds + 0.5, return_when=FIRST_COMPLETED)
            if not done:
                provider_errors.append("Search providers timed out")
                break
            for fut in done:
                pname = futures[fut]
                try:
                    results, err = fut.result()
                except Exception as exc:
                    provider_errors.append(f"{pname}: {exc}")
                    continue
                if results:
                    payload = {
                        "source_type": "online_search",
                        "available": True,
                        "found": True,
                        "provider": pname,
                        "query": query,
                        "result_count": len(results),
                        "results": results,
                        "summary": results[0].get("snippet", ""),
                        "url": results[0].get("url", ""),
                    }
                    with self._cache_lock:
                        self._search_cache[cache_key] = (time.monotonic(), dict(payload))
                    return payload
                if err:
                    provider_errors.append(err)

        # Last-resort fast fallback: DuckDuckGo Instant Answer API
        inst_results, inst_err = self._search_duckduckgo_instant(query, max_results)
        if inst_results:
            payload = {
                "source_type": "online_search",
                "available": True,
                "found": True,
                "provider": "duckduckgo_instant",
                "query": query,
                "result_count": len(inst_results),
                "results": inst_results,
                "summary": inst_results[0].get("snippet", ""),
                "url": inst_results[0].get("url", ""),
            }
            with self._cache_lock:
                self._search_cache[cache_key] = (time.monotonic(), dict(payload))
            return payload
        if inst_err:
            provider_errors.append(inst_err)

        all_failed = len(provider_errors) >= len(primary_providers) + 1
        return {
            "source_type": "online_search",
            "available": not all_failed,
            "found": False,
            "provider": "none",
            "query": query,
            "result_count": 0,
            "results": [],
            "provider_errors": provider_errors,
            "detail": (
                f"Online search providers could not be reached ({'; '.join(provider_errors[:2])})."
                if all_failed
                else "No matching online search results were returned for this query."
            ),
        }

    def tool_fetch_webpage(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_url = str(args["url"]).strip()
        max_chars = max(500, min(_MAX_EXTRACTED_CHARS, int(args.get("max_chars", 2200))))
        question = str(args.get("question") or "").strip()

        if not self.enabled:
            return {
                "source_type": "online_webpage",
                "available": False,
                "fetched": False,
                "url": raw_url,
                "detail": "Online web access is currently disabled in Jarvis settings.",
            }

        ok, current_url, err = validate_public_http_url(raw_url, resolve_dns=True)
        if not ok:
            raise ValueError(err)

        page_cache_key = f"{current_url}::{max_chars}::{question.lower()}"
        now = time.monotonic()
        with self._cache_lock:
            cached_page = self._page_cache.get(page_cache_key)
            if cached_page and (now - cached_page[0]) <= _CACHE_TTL_SECONDS:
                hit = dict(cached_page[1])
                hit["cached"] = True
                return hit

        status = 0
        headers: dict[str, str] = {}
        body = b""

        try:
            for _hop in range(_MAX_REDIRECTS + 1):
                status, headers, body = self._http_request(
                    "GET",
                    current_url,
                    max_bytes=_MAX_WEBPAGE_BYTES,
                )
                if status in (301, 302, 303, 307, 308):
                    location = headers.get("location", "").strip()
                    if not location:
                        break
                    next_url = urllib.parse.urljoin(current_url, location)
                    ok_redir, validated_next, err_redir = validate_public_http_url(next_url, resolve_dns=True)
                    if not ok_redir:
                        raise ValueError(f"Blocked unsafe redirect target: {err_redir}")
                    current_url = validated_next
                    continue
                break
        except ValueError:
            raise
        except Exception as exc:
            return {
                "source_type": "online_webpage",
                "available": False,
                "fetched": False,
                "url": raw_url,
                "detail": f"Failed to fetch webpage: {exc}",
            }

        if status >= 400:
            return {
                "source_type": "online_webpage",
                "available": True,
                "fetched": False,
                "url": raw_url,
                "final_url": current_url,
                "status_code": status,
                "detail": f"Webpage returned HTTP {status}.",
            }

        content_type = headers.get("content-type", "").lower()
        decoded = body.decode("utf-8", errors="replace")

        if "text/html" in content_type or "<html" in decoded[:500].lower():
            extractor = _WebpageTextExtractor()
            extractor.feed(decoded)
            title, text = extractor.result()
        elif "text/plain" in content_type or "application/json" in content_type or "application/xml" in content_type:
            title = urllib.parse.urlparse(current_url).netloc
            text = _WS_RE.sub(" ", decoded).strip()
        else:
            return {
                "source_type": "online_webpage",
                "available": True,
                "fetched": False,
                "url": raw_url,
                "final_url": current_url,
                "content_type": content_type,
                "detail": f"Unsupported non-text content type '{content_type}'.",
            }

        truncated = len(text) > max_chars
        excerpt = rank_relevant_chunks(text, question, max_chars=max_chars) if question else text[:max_chars].strip()
        payload = {
            "source_type": "online_webpage",
            "available": True,
            "fetched": True,
            "url": raw_url,
            "final_url": current_url,
            "status_code": status,
            "source": urllib.parse.urlparse(current_url).netloc.lower().removeprefix("www."),
            "title": title or current_url,
            "content": excerpt,
            "word_count": len(excerpt.split()),
            "truncated": truncated,
        }
        with self._cache_lock:
            self._page_cache[page_cache_key] = (time.monotonic(), dict(payload))
        return payload
