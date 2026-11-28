"""Deterministic intent router for slash commands, desktop/Spotify automation, and LLM chat."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from agents.desktop.desktop_tools import APPROVED_WINDOWS_APPS


class IntentType(str, Enum):
    COMMAND = "command"
    TOOL_REQUEST = "tool_request"
    CLARIFICATION = "clarification"
    CHAT = "chat"
    EMPTY = "empty"


@dataclass(frozen=True)
class RoutedIntent:
    intent_type: IntentType
    raw_text: str
    command: str | None = None
    command_args: list[str] = field(default_factory=list)
    tool_name: str | None = None
    tool_args: dict[str, Any] = field(default_factory=dict)
    summarize_with_llm: bool = False
    clarification_kind: str | None = None
    clarification_prompt: str = ""


_TIME_PATTERNS = (
    re.compile(r"^\s*(?:what\s+(?:is\s+the\s+|time\s+is\s+it)|current\s+time|local\s+time|what\s+day\s+is\s+it|today'?s?\s+date)\??\s*$", re.I),
)
_RAM_PATTERNS = (
    re.compile(r"\b(?:how\s+much\s+ram|check\s+(?:my\s+)?ram|ram\s+usage|memory\s+usage)\b", re.I),
)
_CPU_PATTERNS = (
    re.compile(r"\b(?:cpu\s+usage|check\s+(?:my\s+)?cpu|how\s+much\s+cpu)\b", re.I),
)
_GPU_PATTERNS = (
    re.compile(r"\b(?:gpu\s+usage|vram\s+usage|check\s+(?:my\s+)?(?:gpu|vram))\b", re.I),
)
_TOP_MEM_PROC_PATTERNS = (
    re.compile(r"\b(?:which|what)\s+(?:process|app|application|program)s?\s+(?:is\s+|are\s+)?(?:using|consuming)\s+the\s+most(?:\s+(?:ram|memory))?\b", re.I),
    re.compile(r"\btop\s+(?:memory|ram)\s+process(?:es)?\b", re.I),
)
_TOP_CPU_PROC_PATTERNS = (
    re.compile(r"\b(?:which|what)\s+(?:process|app|application|program)s?\s+(?:is\s+|are\s+)?(?:using|consuming)\s+the\s+most\s+cpu\b", re.I),
    re.compile(r"\btop\s+cpu\s+process(?:es)?\b", re.I),
)
_CLOSE_REFERENCED_APP_RE = re.compile(
    r"^\s*(?:close|stop|terminate|kill|end)\s+(?:it|that|that\s+app|that\s+application|that\s+process)\s*[.!?]?\s*$",
    re.I,
)

# Deterministic music / Spotify / media / volume routing
_OPEN_MUSIC_AND_PREFIX_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|start)\s+(?:the\s+)?(?:spotify|music)(?:\s+app)?\s+and\s+(.+?)\s*$",
    re.I,
)
_PLAY_GENERIC_MUSIC_RE = re.compile(
    r"^\s*(?:please\s+)?play(?:\s+(?:some|this|the))?\s+music(?:\s+please)?\s*[.!?]?\s*$",
    re.I,
)
_PLAY_SPOTIFY_GENERIC_RE = re.compile(
    r"^\s*(?:please\s+)?play(?:\s+(?:some|this|the))?\s+music\s+(?:on|in|with)\s+spotify\s*[.!?]?\s*$|^\s*(?:please\s+)?play(?:\s+on)?\s+spotify\s*[.!?]?\s*$",
    re.I,
)
_PLAY_FAVOURITE_PLAYLIST_RE = re.compile(
    r"^\s*(?:please\s+)?play\s+(?:my\s+)?favou?rite\s+playlist(?:\s+(?:on|in)\s+spotify)?\s*[.!?]?\s*$",
    re.I,
)
_PLAY_PREVIOUS_PLAYLIST_RE = re.compile(
    r"^\s*(?:please\s+)?play\s+(?:the\s+)?(?:previous|last)\s+playlist\s*[.!?]?\s*$",
    re.I,
)
_PLAY_SAVED_TRACKS_RE = re.compile(
    r"^\s*(?:please\s+)?play\s+(?:my\s+)?(?:saved|liked)\s+(?:songs?|tracks?|music)(?:\s+(?:on|in)\s+spotify)?\s*[.!?]?\s*$",
    re.I,
)
_SPOTIFY_STATUS_RE = re.compile(
    r"^\s*(?:please\s+)?(?:(?:check\s+|show\s+)?spotify\s+(?:playback\s+)?status|what(?:'s|\s+is)\s+(?:currently\s+)?playing(?:\s+on\s+spotify)?|current\s+spotify\s+(?:track|song|status))\s*[.!?]?\s*$",
    re.I,
)
_SPOTIFY_DEVICES_RE = re.compile(
    r"^\s*(?:please\s+)?(?:list|show|check|get)\s+(?:my\s+|available\s+)?spotify\s+devices?\s*[.!?]?\s*$|^\s*spotify\s+devices?\s*[.!?]?\s*$",
    re.I,
)
_SPOTIFY_SELECT_DEVICE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:switch|transfer|move)\s+spotify(?:\s+playback)?\s+to\s+(.+?)\s*[.!?]?\s*$|^\s*(?:please\s+)?(?:select|use)\s+spotify\s+device\s+(.+?)\s*[.!?]?\s*$",
    re.I,
)
_SPOTIFY_VOL_SET_RE = re.compile(
    r"^\s*(?:please\s+)?(?:set\s+)?(?:spotify\s+)?volume\s+(?:to\s+)?(\d{1,3})\s*%?\s*[.!?]?\s*$",
    re.I,
)
_PLAY_PLAYLIST_NAMED_RE = re.compile(
    r"^\s*(?:please\s+)?play\s+(?:the\s+|my\s+)?playlist\s+(.+?)(?:\s+(?:on|in)\s+spotify)?\s*[.!?]?\s*$",
    re.I,
)
_PLAY_ARTIST_RE = re.compile(
    r"^\s*(?:please\s+)?play\s+(?:(?:songs?|music|tracks?)\s+by|artist)\s+(.+?)(?:\s+(?:on|in)\s+spotify)?\s*[.!?]?\s*$",
    re.I,
)
_PLAY_SPECIFIC_SONG_RE = re.compile(
    r"^\s*(?:please\s+)?play\s+(?:the\s+song\s+|song\s+|track\s+|this\s+music\s+|music\s+)?(.+?)(?:\s+(?:on|in)\s+spotify)?\s*[.!?]?\s*$",
    re.I,
)
_PAUSE_MUSIC_RE = re.compile(
    r"^\s*(?:please\s+)?(?:pause(?:\s+(?:the\s+)?(?:music|song|track|spotify|playback))?|stop\s+(?:playing|the\s+music|music|spotify))\s*[.!?]?\s*$",
    re.I,
)
_RESUME_MUSIC_RE = re.compile(
    r"^\s*(?:please\s+)?(?:resume(?:\s+(?:the\s+)?(?:music|song|track|spotify|playback))?|unpause(?:\s+music)?|continue\s+playing)\s*[.!?]?\s*$",
    re.I,
)
_NEXT_TRACK_RE = re.compile(
    r"^\s*(?:please\s+)?(?:(?:play|go\s+to|switch\s+to|change\s+to)\s+(?:the\s+)?next\s+(?:song|track|music)|skip(?:\s+(?:to\s+the\s+next|this|the|current))?\s+(?:song|track|music)|next\s+(?:song|track|music)|skip(?:\s+it)?)(?:\s+(?:on|in)\s+spotify)?\s*[.!?]?\s*$",
    re.I,
)
_PREV_TRACK_RE = re.compile(
    r"^\s*(?:please\s+)?(?:(?:play|go\s+back\s+to|switch\s+to)\s+(?:the\s+)?(?:previous|prev|last)\s+(?:song|track|music)|(?:previous|prev|last)\s+(?:song|track|music))(?:\s+(?:on|in)\s+spotify)?\s*[.!?]?\s*$",
    re.I,
)
_VOL_UP_RE = re.compile(
    r"^\s*(?:please\s+)?(?:increase|raise|turn\s+up|boost)\s+(?:the\s+)?volume(?:\s+up)?\s*[.!?]?\s*$|^\s*volume\s+up\s*[.!?]?\s*$",
    re.I,
)
_VOL_DOWN_RE = re.compile(
    r"^\s*(?:please\s+)?(?:decrease|lower|turn\s+down|reduce)\s+(?:the\s+)?volume(?:\s+down)?\s*[.!?]?\s*$|^\s*volume\s+down\s*[.!?]?\s*$",
    re.I,
)
_MUTE_RE = re.compile(
    r"^\s*(?:please\s+)?mute(?:\s+(?:the\s+)?(?:volume|audio|sound|music))?\s*[.!?]?\s*$",
    re.I,
)

# Deterministic approved application launching & follow-up "use the same application"
_OPEN_APP_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|start)\s+([a-z0-9][a-z0-9\s._-]{1,30}?)\s*[.!?]?\s*$",
    re.I,
)
_USE_SAME_APP_RE = re.compile(
    r"^\s*(?:please\s+)?(?:use|open|launch)\s+the\s+same\s+(?:app|application|program|source)\s*[.!?]?\s*$",
    re.I,
)

_NON_MUSIC_PLAY_GUARD = re.compile(
    r"\b(?:game|chess|video|movie|role|pretend|with\s+me|a\s+joke)\b",
    re.I,
)

# Deterministic web search vs. website opening vs. webpage content extraction
_WEB_SEARCH_RE = re.compile(
    r"^\s*(?:please\s+)?(?:search\s+(?:the\s+web|online|internet)\s+for|web\s+search(?:\s+for)?|google|look\s+up\s+(?:online\s+)?)\s+(.+?)\s*[.!?]?\s*$",
    re.I,
)
_FETCH_WEBPAGE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:read|summarize|extract(?:\s+(?:text|content|info|information))?\s+from|fetch|inspect)\s+(?:the\s+(?:page|website|url|article)\s+)?(https?://\S+|(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?)\s*[.!?]?\s*$",
    re.I,
)
_OPEN_WEBSITE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|visit|go\s+to|launch|browse(?:\s+to)?)\s+(?:(?:the\s+)?(?:website|site|url|page)\s+)?(https?://\S+|(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?)\s*[.!?]?\s*$",
    re.I,
)

# Deterministic utility & reference-repository tool patterns (OpenJarvis & Friday)
_CALC_RE = re.compile(
    r"^\s*(?:please\s+)?(?:calculate|compute|evaluate|math|what\s+is|what's)\s+([0-9(][0-9a-zA-Z\s.+\-*/%^×÷(),]+)\s*\??\s*$",
    re.I,
)
_WEATHER_RE = re.compile(
    r"^\s*(?:please\s+)?(?:what(?:'s|\s+is)\s+the\s+weather|weather(?:\s+forecast)?|check\s+(?:the\s+)?weather)\s+(?:in|for|at)\s+([a-zA-Z][a-zA-Z\s,.-]{1,60})\s*\??\s*$",
    re.I,
)
_WORLD_NEWS_RE = re.compile(
    r"^\s*(?:please\s+)?(?:(?:get|give\s+me|show|tell\s+me|check)\s+(?:the\s+)?)?(?:latest\s+|top\s+)?(?:(world|tech|technology|science|business|india)\s+)?(?:world\s+)?(?:news|headlines)(?:\s+(?:about|on)\s+([a-zA-Z0-9\s-]{2,40}))?\s*[.!?]?\s*$",
    re.I,
)
_OPEN_WORLD_MONITOR_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|show)\s+(?:the\s+)?world\s*monitor(?:\s+dashboard)?\s*[.!?]?\s*$",
    re.I,
)
_CONVERT_UNITS_RE = re.compile(
    r"^\s*(?:please\s+)?convert\s+(-?\d+(?:\.\d+)?)\s*°?\s*([a-zA-Z]+)\s+(?:to|in|into)\s+°?\s*([a-zA-Z]+)\s*\??\s*$",
    re.I,
)
_NOTE_ADD_RE = re.compile(
    r"^\s*(?:please\s+)?(?:add|save|take|create)\s+(?:a\s+)?(?:quick\s+)?note\s*[:,-]?\s+(.+?)\s*$",
    re.I,
)
_NOTE_LIST_RE = re.compile(
    r"^\s*(?:please\s+)?(?:show|list|read|view|get)\s+(?:my\s+)?(?:saved\s+)?notes?\s*[.!?]?\s*$",
    re.I,
)
_NOTE_DELETE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:delete|remove)\s+note\s+#?(\d+)\s*[.!?]?\s*$",
    re.I,
)
_CLIPBOARD_READ_RE = re.compile(
    r"^\s*(?:please\s+)?(?:read|show|check|what(?:'s|\s+is)\s+(?:on|in))\s+(?:my\s+)?clipboard\s*\??\s*$",
    re.I,
)


class IntentRouter:
    """Routes user text to slash commands, deterministic desktop/Spotify tools, clarifications, or LLM chat."""

    def route(
        self,
        user_input: str,
        discussed_entities: dict[str, Any] | None = None,
    ) -> RoutedIntent:
        text = user_input.strip()
        if not text:
            return RoutedIntent(intent_type=IntentType.EMPTY, raw_text="")

        entities = discussed_entities or {}

        if text.startswith("/"):
            parts = text.split()
            return RoutedIntent(
                intent_type=IntentType.COMMAND,
                raw_text=text,
                command=parts[0].lower(),
                command_args=parts[1:],
            )

        # ---- System & Resource Queries ----
        if any(p.search(text) for p in _TIME_PATTERNS):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="get_local_time",
                tool_args={},
            )

        if any(p.search(text) for p in _TOP_MEM_PROC_PATTERNS):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="get_top_memory_processes",
                tool_args={"limit": 6},
            )

        if any(p.search(text) for p in _TOP_CPU_PROC_PATTERNS):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="get_top_processes",
                tool_args={"sort_by": "cpu", "limit": 6},
            )

        if any(p.search(text) for p in _RAM_PATTERNS):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="get_memory_usage",
                tool_args={},
            )

        if any(p.search(text) for p in _CPU_PATTERNS):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="get_cpu_usage",
                tool_args={},
            )

        if any(p.search(text) for p in _GPU_PATTERNS):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="get_gpu_status",
                tool_args={},
            )

        if _CLOSE_REFERENCED_APP_RE.match(text) and entities:
            top_proc = entities.get("top_process")
            if isinstance(top_proc, dict) and top_proc.get("pid"):
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="stop_process",
                    tool_args={
                        "pid": int(top_proc["pid"]),
                        "process_name": str(top_proc.get("name") or ""),
                        "force": False,
                    },
                )

        # ---- Spotify Status, Devices, Exact Volume & Playback Transport ----
        if _SPOTIFY_STATUS_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="spotify_status",
                tool_args={},
            )

        if _SPOTIFY_DEVICES_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="spotify_devices",
                tool_args={},
            )

        m_dev = _SPOTIFY_SELECT_DEVICE_RE.match(text)
        if m_dev:
            target_dev = (m_dev.group(1) or m_dev.group(2) or "").strip()
            if target_dev:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="spotify_control",
                    tool_args={"action": "select_device", "device": target_dev},
                )

        m_vol_set = _SPOTIFY_VOL_SET_RE.match(text)
        if m_vol_set:
            pct = max(0, min(100, int(m_vol_set.group(1))))
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="spotify_control",
                tool_args={"action": "volume_set", "volume_percent": pct},
            )

        if _VOL_UP_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="spotify_control",
                tool_args={"action": "volume_up", "steps": 2},
            )

        if _VOL_DOWN_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="spotify_control",
                tool_args={"action": "volume_down", "steps": 2},
            )

        if _MUTE_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="spotify_control",
                tool_args={"action": "mute"},
            )

        if _PAUSE_MUSIC_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="spotify_control",
                tool_args={"action": "pause"},
            )

        if _RESUME_MUSIC_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="spotify_control",
                tool_args={"action": "resume"},
            )

        if _NEXT_TRACK_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="spotify_control",
                tool_args={"action": "next"},
            )

        if _PREV_TRACK_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="spotify_control",
                tool_args={"action": "previous"},
            )

        # ---- Compound "open music/spotify and <action>" ----
        m_open_and = _OPEN_MUSIC_AND_PREFIX_RE.match(text)
        if m_open_and:
            sub_cmd = m_open_and.group(1).strip()
            # Ensure we route the second half directly into Spotify control (auto-launches Spotify if needed)
            enriched_entities = dict(entities)
            enriched_entities["music_source"] = "spotify"
            if re.match(r"^(?:play(?:\s+(?:it|this|that|this\s+music|the\s+music|music|some\s+music))?)\s*[.!?]?$", sub_cmd, re.I):
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="spotify_control",
                    tool_args={"action": "play"},
                )
            sub_route = self.route(sub_cmd, discussed_entities=enriched_entities)
            if sub_route.intent_type == IntentType.TOOL_REQUEST and sub_route.tool_name == "spotify_control":
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name=sub_route.tool_name,
                    tool_args=sub_route.tool_args,
                )

        # ---- Spotify / Music Requests ----
        if _PLAY_GENERIC_MUSIC_RE.match(text):
            # If user already picked Spotify in this conversation, don't ask again
            if str(entities.get("music_source") or "").lower() == "spotify":
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="spotify_control",
                    tool_args={"action": "play"},
                )
            return RoutedIntent(
                intent_type=IntentType.CLARIFICATION,
                raw_text=text,
                clarification_kind="music_source",
                clarification_prompt="Which music source would you like to use (for example, Spotify)?",
            )

        if _PLAY_SPOTIFY_GENERIC_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="spotify_control",
                tool_args={"action": "play"},
            )

        if _PLAY_FAVOURITE_PLAYLIST_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="spotify_control",
                tool_args={"action": "play_favourite"},
            )

        if _PLAY_PREVIOUS_PLAYLIST_RE.match(text):
            prev_pl = str(entities.get("last_playlist") or "").strip()
            if prev_pl:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="spotify_control",
                    tool_args={"action": "play_playlist", "query": prev_pl},
                )
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="spotify_control",
                tool_args={"action": "play_favourite"},
            )

        if _PLAY_SAVED_TRACKS_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="spotify_control",
                tool_args={"action": "play_saved"},
            )

        m_pl = _PLAY_PLAYLIST_NAMED_RE.match(text)
        if m_pl:
            playlist_q = m_pl.group(1).strip()
            if playlist_q:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="spotify_control",
                    tool_args={"action": "play_playlist", "query": playlist_q},
                )

        m_art = _PLAY_ARTIST_RE.match(text)
        if m_art:
            artist_q = m_art.group(1).strip()
            if artist_q:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="spotify_control",
                    tool_args={"action": "play_artist", "query": artist_q},
                )

        m_song = _PLAY_SPECIFIC_SONG_RE.match(text)
        if m_song and not _NON_MUSIC_PLAY_GUARD.search(text):
            target = m_song.group(1).strip()
            # Guard against general chat sentences starting with "play"
            if target and len(target.split()) <= 10:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="spotify_control",
                    tool_args={"action": "play_song", "query": target},
                )

        # ---- Approved Application Launches & Follow-up ("Use the same application") ----
        if _USE_SAME_APP_RE.match(text):
            last_app = str(entities.get("last_application") or entities.get("music_source") or "").strip().lower()
            if last_app in APPROVED_WINDOWS_APPS:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="open_application",
                    tool_args={"app_name": last_app},
                )

        # ---- Web Search, Webpage Extraction, and Website Opening (Clearly Distinguished) ----
        m_search = _WEB_SEARCH_RE.match(text)
        if m_search:
            q = re.sub(r"\s+online\s*$", "", m_search.group(1).strip(), flags=re.I).strip()
            if q:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="web_search",
                    tool_args={"query": q, "max_results": 5},
                )

        m_fetch = _FETCH_WEBPAGE_RE.match(text)
        if m_fetch:
            raw_u = m_fetch.group(1).strip().rstrip(".,;)")
            if raw_u:
                normalized = raw_u if "://" in raw_u else f"https://{raw_u}"
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="fetch_webpage",
                    tool_args={"url": normalized},
                )

        m_site = _OPEN_WEBSITE_RE.match(text)
        if m_site:
            raw_u = m_site.group(1).strip().rstrip(".,;)")
            if raw_u and raw_u.lower() not in APPROVED_WINDOWS_APPS:
                normalized = raw_u if "://" in raw_u else f"https://{raw_u}"
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="open_website",
                    tool_args={"url": normalized},
                )

        # ---- Reference Repo & Local Utility Tools (OpenJarvis + Friday) ----
        if _OPEN_WORLD_MONITOR_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="open_world_monitor",
                tool_args={},
            )

        m_wx = _WEATHER_RE.match(text)
        if m_wx:
            loc = m_wx.group(1).strip().rstrip("?.!")
            if loc:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="get_weather",
                    tool_args={"location": loc},
                )

        m_news = _WORLD_NEWS_RE.match(text)
        if m_news:
            topic = (m_news.group(2) or m_news.group(1) or "world").strip().lower()
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="get_world_news",
                tool_args={"topic": topic, "limit": 5},
            )

        m_conv = _CONVERT_UNITS_RE.match(text)
        if m_conv:
            try:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="convert_units",
                    tool_args={
                        "value": float(m_conv.group(1)),
                        "from_unit": m_conv.group(2).strip(),
                        "to_unit": m_conv.group(3).strip(),
                    },
                )
            except ValueError:
                pass

        m_calc = _CALC_RE.match(text)
        if m_calc:
            expr = m_calc.group(1).strip()
            if any(op in expr for op in ("+", "-", "*", "/", "%", "^", "×", "÷", "(")):
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="calculator",
                    tool_args={"expression": expr},
                )

        m_note_add = _NOTE_ADD_RE.match(text)
        if m_note_add:
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="manage_notes",
                tool_args={"action": "add", "text": m_note_add.group(1).strip()},
            )

        if _NOTE_LIST_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="manage_notes",
                tool_args={"action": "list"},
            )

        m_note_del = _NOTE_DELETE_RE.match(text)
        if m_note_del:
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="manage_notes",
                tool_args={"action": "delete", "note_id": int(m_note_del.group(1))},
            )

        if _CLIPBOARD_READ_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="clipboard_tool",
                tool_args={"action": "read"},
            )

        m_app = _OPEN_APP_RE.match(text)
        if m_app:
            candidate_app = m_app.group(1).strip().lower()
            if candidate_app in APPROVED_WINDOWS_APPS:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="open_application",
                    tool_args={"app_name": candidate_app},
                )

        return RoutedIntent(intent_type=IntentType.CHAT, raw_text=text)
