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
    r"\b(?:game|chess|video|movie|youtube|role|pretend|with\s+me|a\s+joke)\b",
    re.I,
)

# Deterministic ChatGPT & Gemini control (Chrome DOM + Desktop fallback)
_AI_DESKTOP_NEW_CHAT_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|start)\s+(?:a\s+)?new\s+chat\s+(?:in|on)\s+(chatgpt|gemini)\s+desktop(?:\s+app)?\s*[.!?]?\s*$",
    re.I,
)
_AI_DESKTOP_OPEN_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|start|switch\s+to|focus)\s+(?:the\s+)?(chatgpt|gemini)\s+desktop(?:\s+app)?\s*[.!?]?\s*$",
    re.I,
)
_AI_NEW_CHAT_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|start|create)\s+(?:a\s+)?new\s+(?:(chatgpt|gemini)\s+chat|chat\s+(?:in|on)\s+(chatgpt|gemini))\s*[.!?]?\s*$|^\s*(?:please\s+)?new\s+(?:(chatgpt|gemini)\s+chat|chat\s+(?:in|on)\s+(chatgpt|gemini))\s*[.!?]?\s*$",
    re.I,
)
_AI_NEW_CHAT_ACTIVE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|start|create)?\s*(?:a\s+)?new\s+chat\s*[.!?]?\s*$",
    re.I,
)
_AI_LIST_CHATS_RE = re.compile(
    r"^\s*(?:please\s+)?(?:(?:list|show|get)\s+(?:my\s+|recent\s+|previous\s+)?(chatgpt|gemini)\s+chats?|what\s+chats?\s+(?:do\s+i\s+have\s+)?(?:in|on)\s+(chatgpt|gemini)|(?:list|show)\s+(?:my\s+|previous\s+)?chats?\s+(?:in|on)\s+(chatgpt|gemini))\s*[.!?]?\s*$",
    re.I,
)
_AI_OPEN_NAMED_CHAT_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|switch\s+to|go\s+to|resume|find)\s+(?:my\s+|the\s+|previous\s+)?(?:chat\s+(?:named\s+|called\s+)?[\"']?(.+?)[\"']?|[\"']?(.+?)[\"']?\s+chat)\s+(?:in|on)\s+(chatgpt|gemini)\s*[.!?]?\s*$|^\s*(?:please\s+)?(?:in|on)\s+(chatgpt|gemini)[,\s]+(?:open|switch\s+to|go\s+to)\s+(?:my\s+|the\s+)?(?:chat\s+)?[\"']?(.+?)[\"']?(?:\s+chat)?\s*[.!?]?\s*$",
    re.I,
)
_AI_OPEN_NAMED_CHAT_ACTIVE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|switch\s+to|go\s+to)\s+(?:my\s+|the\s+|previous\s+)?(?:chat\s+(?:named\s+|called\s+)?[\"']?(.+?)[\"']?|[\"']?(.+?)[\"']?\s+chat)\s*[.!?]?\s*$",
    re.I,
)
_AI_SEND_PROMPT_RE = re.compile(
    r"^\s*(?:please\s+)?ask\s+(chatgpt|gemini)\s+(?:to\s+)?(.+?)\s*$|^\s*(?:please\s+)?(?:send|type)\s+[\"']?(.+?)[\"']?\s+(?:to|in)\s+(chatgpt|gemini)\s*$",
    re.I,
)
_AI_READ_REPLY_RE = re.compile(
    r"^\s*(?:please\s+)?(?:read\s+(?:the\s+)?(?:latest\s+|last\s+)?(chatgpt|gemini)\s+(?:reply|response|answer)|what\s+did\s+(chatgpt|gemini)\s+(?:say|reply|answer))\s*[.!?]?\s*$",
    re.I,
)
_AI_READ_REPLY_ACTIVE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:read\s+(?:the\s+)?(?:latest\s+|last\s+)?(?:reply|response|answer)|what\s+did\s+it\s+say)\s*[.!?]?\s*$",
    re.I,
)
_AI_OPEN_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|start|go\s+to)\s+(?:the\s+)?(chatgpt|gemini)(?:\s+(?:web|in\s+chrome))?\s*[.!?]?\s*$",
    re.I,
)

# Deterministic YouTube, Gmail, Google Drive, WhatsApp Web & Discord routes
_YT_SEARCH_RE = re.compile(
    r"^\s*(?:please\s+)?(?:search|find|look\s+up)\s+(?:on\s+)?youtube\s+for\s+(.+?)\s*[.!?]?\s*$|^\s*(?:please\s+)?(?:search|find)\s+(.+?)\s+on\s+youtube\s*[.!?]?\s*$",
    re.I,
)
_YT_MEDIA_RE = re.compile(
    r"^\s*(?:please\s+)?(pause|play|resume)\s+(?:the\s+)?youtube(?:\s+video)?\s*[.!?]?\s*$",
    re.I,
)
_YT_OPEN_VIDEO_RE = re.compile(
    r"^\s*(?:please\s+)?(?:play|open|watch)\s+(?:the\s+)?(first|second|third|\d+(?:st|nd|rd|th)?)\s+(?:youtube\s+)?video(?:\s+on\s+youtube)?\s*[.!?]?\s*$|^\s*(?:please\s+)?(?:play|open|watch)\s+(?:video\s+)?(.+?)\s+on\s+youtube\s*[.!?]?\s*$",
    re.I,
)
_YT_OPEN_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|go\s+to)\s+(?:the\s+)?youtube(?:\s+(?:web|in\s+chrome))?\s*[.!?]?\s*$",
    re.I,
)
_GMAIL_SEARCH_RE = re.compile(
    r"^\s*(?:please\s+)?(?:search|find)\s+(?:in\s+)?gmail\s+for\s+(.+?)\s*[.!?]?\s*$|^\s*(?:please\s+)?(?:search|find)\s+(.+?)\s+in\s+gmail\s*[.!?]?\s*$",
    re.I,
)
_GMAIL_READ_RE = re.compile(
    r"^\s*(?:please\s+)?(?:check|read|show|list)\s+(?:my\s+)?(?:gmail|emails?|inbox)\s*[.!?]?\s*$",
    re.I,
)
_GMAIL_OPEN_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|go\s+to)\s+(?:my\s+)?gmail(?:\s+in\s+chrome)?\s*[.!?]?\s*$",
    re.I,
)
_DRIVE_SEARCH_RE = re.compile(
    r"^\s*(?:please\s+)?(?:search|find)\s+(?:in\s+)?google\s+drive\s+for\s+(.+?)\s*[.!?]?\s*$|^\s*(?:please\s+)?(?:search|find)\s+(.+?)\s+in\s+google\s+drive\s*[.!?]?\s*$",
    re.I,
)
_DRIVE_READ_RE = re.compile(
    r"^\s*(?:please\s+)?(?:read|list|show|check)\s+(?:my\s+)?google\s+drive(?:\s+files?)?\s*[.!?]?\s*$",
    re.I,
)
_DRIVE_OPEN_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|go\s+to)\s+(?:my\s+)?google\s+drive(?:\s+in\s+chrome)?\s*[.!?]?\s*$",
    re.I,
)
_MSG_APP_SEND_RE = re.compile(
    r"^\s*(?:please\s+)?send\s+[\"']?(.+?)[\"']?\s+to\s+(.+?)\s+on\s+(whatsapp|discord)(?:\s+web)?\s*[.!?]?\s*$",
    re.I,
)
_MSG_APP_OPEN_CHAT_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|switch\s+to|go\s+to)\s+(?:(whatsapp|discord)\s+(?:chat|channel|dm)\s+(?:with\s+)?(.+?)|(?:chat\s+with\s+)?(.+?)\s+(?:chat|channel)?\s*on\s+(whatsapp|discord)(?:\s+web)?)\s*[.!?]?\s*$",
    re.I,
)
_MSG_APP_READ_RE = re.compile(
    r"^\s*(?:please\s+)?(?:read|check|show)\s+(?:my\s+|latest\s+|recent\s+)?(whatsapp|discord)(?:\s+web)?\s+(?:messages?|chats?)\s*[.!?]?\s*$|^\s*(?:please\s+)?read\s+(whatsapp|discord)(?:\s+web)?\s*[.!?]?\s*$",
    re.I,
)
_MSG_APP_DESKTOP_OPEN_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|start|switch\s+to|focus)\s+(?:the\s+)?(whatsapp|discord)\s+(?:desktop|app)\s*[.!?]?\s*$",
    re.I,
)
_MSG_APP_OPEN_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|go\s+to)\s+(?:the\s+)?(whatsapp|discord)(?:\s+web)?\s*[.!?]?\s*$",
    re.I,
)

# Deterministic Windows Desktop Window Control
_DESKTOP_LIST_WINDOWS_RE = re.compile(
    r"^\s*(?:please\s+)?(?:(?:list|show|get)\s+(?:all\s+|my\s+)?open\s+windows?|what\s+(?:apps?|windows?)\s+are\s+open)\s*[.!?]?\s*$",
    re.I,
)
_DESKTOP_FOCUS_WINDOW_RE = re.compile(
    r"^\s*(?:please\s+)?(?:switch\s+to|focus(?:\s+on)?|bring\s+up)\s+(?:the\s+)?([a-z0-9][a-z0-9\s._-]{1,36}?)(?:\s+(?:window|app|desktop))?\s*[.!?]?\s*$",
    re.I,
)

# Deterministic Chrome profile selection & screenshot-free DOM browser control
_LIST_CHROME_PROFILES_RE = re.compile(
    r"^\s*(?:please\s+)?(?:(?:list|show|check|get)\s+(?:my\s+|available\s+)?chrome\s+profiles?|what\s+chrome\s+profiles?(?:\s+do\s+i\s+have)?|chrome\s+profiles?)\s*[.!?]?\s*$",
    re.I,
)
_OPEN_CHROME_COMPOUND_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|start)\s+(?:the\s+)?(?:google\s+chrome|chrome|web\s+browser|browser)(?:\s+(?:with|using|in)\s+(?:the\s+)?(?:profile\s+)?(.+?)(?:\s+profile)?)?\s+and\s+(.+?)\s*[.!?]?\s*$",
    re.I,
)
_OPEN_CHROME_PROFILE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|start)\s+(?:the\s+)?(?:google\s+chrome|chrome|web\s+browser|browser)\s+(?:with|using|in)\s+(?:the\s+)?(?:profile\s+)?(.+?)(?:\s+profile)?\s*[.!?]?\s*$|^\s*(?:please\s+)?(?:open|launch|start)\s+(?:the\s+)?(?:google\s+chrome|chrome|web\s+browser|browser)\s+profile\s+(.+?)\s*[.!?]?\s*$",
    re.I,
)
_OPEN_CHROME_PLAIN_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open|launch|start)\s+(?:the\s+)?(?:google\s+chrome|chrome|web\s+browser|browser)(?:\s+app)?\s*[.!?]?\s*$",
    re.I,
)
_NEW_TAB_AND_SEARCH_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open\s+)?(?:a\s+)?new\s+tab\s+(?:and\s+)?(?:(search|google|look\s+up)\s+(?:for\s+)?)?(.+?)\s*[.!?]?\s*$",
    re.I,
)
_SEARCH_IN_NEW_TAB_RE = re.compile(
    r"^\s*(?:please\s+)?(search|google|look\s+up)\s+(?:for\s+)?(.+?)\s+in\s+(?:a\s+)?new\s+tab\s*[.!?]?\s*$",
    re.I,
)
_NEW_TAB_PLAIN_RE = re.compile(
    r"^\s*(?:please\s+)?(?:open\s+)?(?:a\s+)?new\s+tab(?:\s+(?:to|and\s+(?:go\s+to|open|visit))\s+(https?://\S+|(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?))?\s*[.!?]?\s*$",
    re.I,
)
_LIST_TABS_RE = re.compile(
    r"^\s*(?:please\s+)?(?:(?:list|show|get)\s+(?:all\s+|my\s+|open\s+)?(?:chrome\s+|browser\s+)?tabs?|what\s+(?:chrome\s+|browser\s+)?tabs?\s+are\s+open)\s*[.!?]?\s*$",
    re.I,
)
_SWITCH_TAB_RE = re.compile(
    r"^\s*(?:please\s+)?(?:switch|go|change|focus)\s+(?:to\s+)?(?:chrome\s+|browser\s+)?tab\s+(.+?)\s*[.!?]?\s*$|^\s*(?:please\s+)?switch\s+tab\s+to\s+(.+?)\s*[.!?]?\s*$",
    re.I,
)
_CLOSE_TAB_RE = re.compile(
    r"^\s*(?:please\s+)?close\s+(?:(this|current|active)\s+tab|tab(?:\s+(.+?))?)\s*[.!?]?\s*$",
    re.I,
)
_BROWSER_SEARCH_EXPLICIT_RE = re.compile(
    r"^\s*(?:please\s+)?(search|google|look\s+up)\s+(?:for\s+)?(.+?)\s+in\s+(?:the\s+)?(?:google\s+chrome|chrome|browser|this\s+tab|current\s+tab)\s*[.!?]?\s*$",
    re.I,
)
_BROWSER_SEARCH_ACTIVE_RE = re.compile(
    r"^\s*(?:please\s+)?search(?:\s+for)?\s+(.+?)\s*[.!?]?\s*$",
    re.I,
)
_PAGE_CHECK_EXIST_RE = re.compile(
    r"^\s*(?:please\s+)?(?:does|is|check\s+(?:if|whether))\s+(.+?)\s+(?:exist(?:s|ing)?|present|mentioned|shown|listed|appear(?:s|ing)?|there)\s+(?:on|in)\s+(?:this|the|current)\s+(?:page|tab|site|website)\s*[.!?]?\s*$|^\s*(?:please\s+)?(?:is|are)\s+(.+?)\s+(?:on|in)\s+(?:this|the|current)\s+(?:page|tab|site|website)\s*[.!?]?\s*$",
    re.I,
)
_READ_CURRENT_PAGE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:(?:read|summarize|inspect|describe|explain)\s+(?:this|the|current)\s+(?:page|tab|webpage|article|site)|what(?:'s|\s+is)\s+on\s+(?:this|the|current)\s+(?:page|tab)|what\s+does\s+(?:this|the|current)\s+(?:page|tab|it)\s+say(?:\s+about\s+(.+?))?|tell\s+me\s+(?:what(?:'s|\s+is)\s+on|about)\s+(?:this|the|current)\s+(?:page|tab))\s*[.!?]?\s*$",
    re.I,
)
_BROWSER_CLICK_RE = re.compile(
    r"^\s*(?:please\s+)?(?:click(?:\s+on)?|press|tap|select)\s+(?:the\s+)?(.+?)\s*[.!?]?\s*$",
    re.I,
)
_BROWSER_TYPE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:type|enter|write|fill(?:\s+in)?)\s+[\"']?(.+?)[\"']?(?:\s+(?:into|in)\s+(?:the\s+)?(.+?))?(?:\s+and\s+(submit|press\s+enter|hit\s+enter|search))?\s*[.!?]?\s*$",
    re.I,
)
_BROWSER_SCROLL_RE = re.compile(
    r"^\s*(?:please\s+)?scroll\s+(?:to\s+(?:the\s+)?)?(down|up|top|bottom)(?:\s+(?:the\s+)?page)?\s*[.!?]?\s*$",
    re.I,
)

# Deterministic web search vs. website opening vs. webpage content extraction
_WEB_SEARCH_RE = re.compile(
    r"^\s*(?:please\s+)?(?:search\s+(?:the\s+web|online|internet)\s+for|web\s+search(?:\s+for)?|google|look\s+up\s+(?:online\s+)?)\s+(.+?)\s*[.!?]?\s*$",
    re.I,
)
_EXISTENCE_WEB_CHECK_RE = re.compile(
    r"^\s*(?:please\s+)?(?:does|do)\s+(.+?)\s+exist(?:\s+(?:in\s+real\s+life|online|yet|now|today))?\s*\??\s*$|^\s*(?:please\s+)?(?:check|verify|find\s+out|see)\s+(?:if|whether)\s+(.+?)\s+exists?\s*[.!?]?\s*$|^\s*(?:is|are)\s+there\s+(?:a|an|any)\s+(?:real\s+|actual\s+)?(.+?)(?:\s+out\s+there|\s+in\s+real\s+life|\s+that\s+exists)?\s*\?\s*$",
    re.I,
)
_LOCAL_FILE_EXIST_GUARD = re.compile(
    r"\b(?:file|folder|directory|path|config|script|repo|module|class|function|variable)\b",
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
_ASCII_DRAW_RE = re.compile(
    r"^\s*(?:please\s+)?(?:ascii[\s_-]?draw|draw\s+(?:an?\s+)?(?:ascii\s+)?(box|filled\s+box|rectangle|table|tree|flowchart|diagram|banner))\s*(?::|for|of|with|around)?\s*(.+?)\s*$",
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

        # ---- ChatGPT & Gemini Control (Chrome Web DOM + Desktop Fallback) ----
        active_web_app = str(entities.get("active_web_app") or "").strip().lower()

        m_ai_desk_nc = _AI_DESKTOP_NEW_CHAT_RE.match(text)
        if m_ai_desk_nc:
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="desktop_window_control",
                tool_args={"action": "shortcut", "app_name": m_ai_desk_nc.group(1).lower(), "shortcut": "new_chat"},
            )

        m_ai_desk_open = _AI_DESKTOP_OPEN_RE.match(text)
        if m_ai_desk_open:
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="desktop_window_control",
                tool_args={"action": "focus", "app_name": m_ai_desk_open.group(1).lower()},
            )

        m_ai_nc = _AI_NEW_CHAT_RE.match(text)
        if m_ai_nc:
            app_name = (m_ai_nc.group(1) or m_ai_nc.group(2) or m_ai_nc.group(3) or m_ai_nc.group(4) or "").lower()
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="ai_chat_control",
                tool_args={"app": app_name, "action": "new_chat"},
            )

        if active_web_app in ("chatgpt", "gemini") and _AI_NEW_CHAT_ACTIVE_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="ai_chat_control",
                tool_args={"app": active_web_app, "action": "new_chat"},
            )

        m_ai_list = _AI_LIST_CHATS_RE.match(text)
        if m_ai_list:
            app_name = (m_ai_list.group(1) or m_ai_list.group(2) or m_ai_list.group(3) or "").lower()
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="ai_chat_control",
                tool_args={"app": app_name, "action": "list_chats"},
            )

        m_ai_named = _AI_OPEN_NAMED_CHAT_RE.match(text)
        if m_ai_named:
            chat_name = (m_ai_named.group(1) or m_ai_named.group(2) or m_ai_named.group(5) or "").strip()
            app_name = (m_ai_named.group(3) or m_ai_named.group(4) or "").lower()
            if chat_name and app_name:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="ai_chat_control",
                    tool_args={"app": app_name, "action": "open_chat", "chat_name": chat_name},
                )

        if active_web_app in ("chatgpt", "gemini"):
            m_ai_named_act = _AI_OPEN_NAMED_CHAT_ACTIVE_RE.match(text)
            if m_ai_named_act:
                chat_name = (m_ai_named_act.group(1) or m_ai_named_act.group(2) or "").strip()
                if chat_name:
                    return RoutedIntent(
                        intent_type=IntentType.TOOL_REQUEST,
                        raw_text=text,
                        tool_name="ai_chat_control",
                        tool_args={"app": active_web_app, "action": "open_chat", "chat_name": chat_name},
                    )

        m_ai_send = _AI_SEND_PROMPT_RE.match(text)
        if m_ai_send:
            app_name = (m_ai_send.group(1) or m_ai_send.group(4) or "").lower()
            prompt_text = (m_ai_send.group(2) or m_ai_send.group(3) or "").strip()
            if app_name and prompt_text:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="ai_chat_control",
                    tool_args={"app": app_name, "action": "send_prompt", "prompt": prompt_text},
                )

        m_ai_read = _AI_READ_REPLY_RE.match(text)
        if m_ai_read:
            app_name = (m_ai_read.group(1) or m_ai_read.group(2) or "").lower()
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="ai_chat_control",
                tool_args={"app": app_name, "action": "read_reply"},
            )

        if active_web_app in ("chatgpt", "gemini") and _AI_READ_REPLY_ACTIVE_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="ai_chat_control",
                tool_args={"app": active_web_app, "action": "read_reply"},
            )

        m_ai_open = _AI_OPEN_RE.match(text)
        if m_ai_open:
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="ai_chat_control",
                tool_args={"app": m_ai_open.group(1).lower(), "action": "open"},
            )

        # ---- YouTube, Gmail, Google Drive, WhatsApp Web & Discord ----
        m_yt_search = _YT_SEARCH_RE.match(text)
        if m_yt_search:
            q = (m_yt_search.group(1) or m_yt_search.group(2) or "").strip()
            if q:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="web_app_control",
                    tool_args={"app": "youtube", "action": "search", "query": q},
                )

        m_yt_media = _YT_MEDIA_RE.match(text)
        if m_yt_media:
            act = "pause" if m_yt_media.group(1).lower() == "pause" else "play"
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="web_app_control",
                tool_args={"app": "youtube", "action": act},
            )

        m_yt_vid = _YT_OPEN_VIDEO_RE.match(text)
        if m_yt_vid:
            raw_target = (m_yt_vid.group(1) or m_yt_vid.group(2) or "1").strip()
            ordinal_map = {"first": "1", "second": "2", "third": "3", "1st": "1", "2nd": "2", "3rd": "3"}
            norm_target = ordinal_map.get(raw_target.lower(), re.sub(r"(?:st|nd|rd|th)$", "", raw_target, flags=re.I))
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="web_app_control",
                tool_args={"app": "youtube", "action": "open_video", "target": norm_target},
            )

        if _YT_OPEN_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="web_app_control",
                tool_args={"app": "youtube", "action": "open"},
            )

        m_gm_search = _GMAIL_SEARCH_RE.match(text)
        if m_gm_search:
            q = (m_gm_search.group(1) or m_gm_search.group(2) or "").strip()
            if q:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="web_app_control",
                    tool_args={"app": "gmail", "action": "search", "query": q},
                )

        if _GMAIL_READ_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="web_app_control",
                tool_args={"app": "gmail", "action": "read"},
            )

        if _GMAIL_OPEN_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="web_app_control",
                tool_args={"app": "gmail", "action": "open"},
            )

        m_dr_search = _DRIVE_SEARCH_RE.match(text)
        if m_dr_search:
            q = (m_dr_search.group(1) or m_dr_search.group(2) or "").strip()
            if q:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="web_app_control",
                    tool_args={"app": "drive", "action": "search", "query": q},
                )

        if _DRIVE_READ_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="web_app_control",
                tool_args={"app": "drive", "action": "read"},
            )

        if _DRIVE_OPEN_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="web_app_control",
                tool_args={"app": "drive", "action": "open"},
            )

        m_msg_send = _MSG_APP_SEND_RE.match(text)
        if m_msg_send:
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="web_app_control",
                tool_args={
                    "app": m_msg_send.group(3).lower(),
                    "action": "send_message",
                    "target": m_msg_send.group(2).strip(),
                    "message": m_msg_send.group(1).strip(),
                },
            )

        m_msg_chat = _MSG_APP_OPEN_CHAT_RE.match(text)
        if m_msg_chat:
            app_name = (m_msg_chat.group(1) or m_msg_chat.group(4) or "").lower()
            target = (m_msg_chat.group(2) or m_msg_chat.group(3) or "").strip()
            if app_name and target:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="web_app_control",
                    tool_args={"app": app_name, "action": "open_chat", "target": target},
                )

        m_msg_read = _MSG_APP_READ_RE.match(text)
        if m_msg_read:
            app_name = (m_msg_read.group(1) or m_msg_read.group(2) or "").lower()
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="web_app_control",
                tool_args={"app": app_name, "action": "read"},
            )

        m_msg_desk = _MSG_APP_DESKTOP_OPEN_RE.match(text)
        if m_msg_desk:
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="desktop_window_control",
                tool_args={"action": "focus", "app_name": m_msg_desk.group(1).lower()},
            )

        m_msg_open = _MSG_APP_OPEN_RE.match(text)
        if m_msg_open:
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="web_app_control",
                tool_args={"app": m_msg_open.group(1).lower(), "action": "open"},
            )

        # ---- Native Windows Desktop Window Listing & Focus Switching ----
        if _DESKTOP_LIST_WINDOWS_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="desktop_window_control",
                tool_args={"action": "list"},
            )

        m_win_focus = _DESKTOP_FOCUS_WINDOW_RE.match(text)
        if m_win_focus:
            target_app = m_win_focus.group(1).strip()
            low_target = target_app.lower()
            if not re.match(r"^(?:chrome\s+|browser\s+)?tab\b", low_target) and not low_target.startswith("spotify "):
                if low_target in APPROVED_WINDOWS_APPS or low_target in ("file explorer", "vs code", "vscode", "code", "terminal", "chrome"):
                    return RoutedIntent(
                        intent_type=IntentType.TOOL_REQUEST,
                        raw_text=text,
                        tool_name="desktop_window_control",
                        tool_args={"action": "focus", "app_name": low_target},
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

        # ---- Chrome Profile Selection & Screenshot-Free DOM Browser Control ----
        if _LIST_CHROME_PROFILES_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="list_chrome_profiles",
                tool_args={},
            )

        m_chrome_comp = _OPEN_CHROME_COMPOUND_RE.match(text)
        if m_chrome_comp:
            prof = (m_chrome_comp.group(1) or "").strip()
            follow = (m_chrome_comp.group(2) or "").strip()
            args: dict[str, Any] = {}
            if prof:
                args["profile"] = prof
            m_follow_search = re.match(r"^(search|google|look\s+up)\s+(?:for\s+)?(.+?)$", follow, re.I)
            m_follow_url = re.match(
                r"^(?:go\s+to|open|visit|navigate\s+to)\s+(https?://\S+|(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?)$",
                follow,
                re.I,
            )
            if m_follow_search:
                args["search_query"] = m_follow_search.group(2).strip()
                args["engine"] = "google" if m_follow_search.group(1).lower() == "google" else "fast"
            elif m_follow_url:
                raw_u = m_follow_url.group(1).strip()
                args["url"] = raw_u if "://" in raw_u else f"https://{raw_u}"
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="browser_open_chrome",
                tool_args=args,
            )

        m_chrome_prof = _OPEN_CHROME_PROFILE_RE.match(text)
        if m_chrome_prof:
            prof = (m_chrome_prof.group(1) or m_chrome_prof.group(2) or "").strip()
            if prof:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="browser_open_chrome",
                    tool_args={"profile": prof},
                )

        if _OPEN_CHROME_PLAIN_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="browser_open_chrome",
                tool_args={},
            )

        m_new_tab_plain = _NEW_TAB_PLAIN_RE.match(text)
        if m_new_tab_plain:
            raw_u = (m_new_tab_plain.group(1) or "").strip().rstrip(".,;)")
            t_args: dict[str, Any] = {}
            if raw_u:
                t_args["url"] = raw_u if "://" in raw_u else f"https://{raw_u}"
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="browser_new_tab",
                tool_args=t_args,
            )

        m_search_nt = _SEARCH_IN_NEW_TAB_RE.match(text)
        if m_search_nt:
            verb = m_search_nt.group(1).lower()
            q = m_search_nt.group(2).strip()
            if q:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="browser_search",
                    tool_args={"query": q, "new_tab": True, "engine": "google" if verb == "google" else "fast"},
                )

        m_nt_search = _NEW_TAB_AND_SEARCH_RE.match(text)
        if m_nt_search and m_nt_search.group(1):
            verb = m_nt_search.group(1).lower()
            q = m_nt_search.group(2).strip()
            if q:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="browser_search",
                    tool_args={"query": q, "new_tab": True, "engine": "google" if verb == "google" else "fast"},
                )

        if _LIST_TABS_RE.match(text):
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="browser_list_tabs",
                tool_args={},
            )

        m_sw_tab = _SWITCH_TAB_RE.match(text)
        if m_sw_tab:
            target = (m_sw_tab.group(1) or m_sw_tab.group(2) or "").strip()
            if target:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="browser_switch_tab",
                    tool_args={"target": target},
                )

        m_cl_tab = _CLOSE_TAB_RE.match(text)
        if m_cl_tab:
            target = (m_cl_tab.group(1) or m_cl_tab.group(2) or "current").strip()
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="browser_close_tab",
                tool_args={"target": target},
            )

        m_bsearch_exp = _BROWSER_SEARCH_EXPLICIT_RE.match(text)
        if m_bsearch_exp:
            verb = m_bsearch_exp.group(1).lower()
            q = m_bsearch_exp.group(2).strip()
            if q:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="browser_search",
                    tool_args={"query": q, "new_tab": False, "engine": "google" if verb == "google" else "fast"},
                )

        m_page_exist = _PAGE_CHECK_EXIST_RE.match(text)
        if m_page_exist:
            term = (m_page_exist.group(1) or m_page_exist.group(2) or "").strip().strip("\"'")
            if term:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="browser_read_page",
                    tool_args={"check_term": term, "question": text},
                )

        m_read_page = _READ_CURRENT_PAGE_RE.match(text)
        if m_read_page:
            topic = (m_read_page.group(1) or "").strip()
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="browser_read_page",
                tool_args={"question": text, "check_term": topic},
            )

        if entities.get("browser_active"):
            m_scroll = _BROWSER_SCROLL_RE.match(text)
            if m_scroll:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="browser_scroll",
                    tool_args={"direction": m_scroll.group(1).lower()},
                )

            m_click = _BROWSER_CLICK_RE.match(text)
            if m_click:
                target = m_click.group(1).strip()
                if target and len(target.split()) <= 10:
                    return RoutedIntent(
                        intent_type=IntentType.TOOL_REQUEST,
                        raw_text=text,
                        tool_name="browser_click",
                        tool_args={"target": target},
                    )

            m_type = _BROWSER_TYPE_RE.match(text)
            if m_type:
                typed_text = (m_type.group(1) or "").strip()
                field_target = (m_type.group(2) or "").strip()
                submit_flag = bool(m_type.group(3))
                if typed_text:
                    return RoutedIntent(
                        intent_type=IntentType.TOOL_REQUEST,
                        raw_text=text,
                        tool_name="browser_type",
                        tool_args={"text": typed_text, "target": field_target, "submit": submit_flag},
                    )

        # Scroll works even if browser_active wasn't recorded yet in a fresh session
        m_scroll_any = _BROWSER_SCROLL_RE.match(text)
        if m_scroll_any:
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="browser_scroll",
                tool_args={"direction": m_scroll_any.group(1).lower()},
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

        if entities.get("browser_active"):
            m_bsearch_act = _BROWSER_SEARCH_ACTIVE_RE.match(text)
            if m_bsearch_act:
                q = m_bsearch_act.group(1).strip()
                if q and not q.lower().startswith(("files", "my files", "notes")):
                    return RoutedIntent(
                        intent_type=IntentType.TOOL_REQUEST,
                        raw_text=text,
                        tool_name="browser_search",
                        tool_args={"query": q, "new_tab": False, "engine": "fast"},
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

        # Live online verification for "does X exist?" / "check if X exists" / "is there a X?"
        m_exist = _EXISTENCE_WEB_CHECK_RE.match(text)
        if m_exist and not _LOCAL_FILE_EXIST_GUARD.search(text):
            subject = (m_exist.group(1) or m_exist.group(2) or m_exist.group(3) or "").strip()
            if subject and len(subject.split()) <= 14:
                return RoutedIntent(
                    intent_type=IntentType.TOOL_REQUEST,
                    raw_text=text,
                    tool_name="web_search",
                    tool_args={"query": text, "max_results": 5},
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

        m_ascii = _ASCII_DRAW_RE.match(text)
        if m_ascii:
            kind = (m_ascii.group(1) or "box").strip().lower().replace(" ", "_")
            if kind in ("diagram", "flowchart"):
                kind = "flow"
            elif kind == "rectangle":
                kind = "box"
            payload = m_ascii.group(2).strip()
            return RoutedIntent(
                intent_type=IntentType.TOOL_REQUEST,
                raw_text=text,
                tool_name="ascii_draw",
                tool_args={"mode": kind, "text": payload},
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
