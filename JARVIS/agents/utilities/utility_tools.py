"""Utility & reference-adapted MCP tools for JARVIS.

Adapted and integrated cleanly from the project's open-source reference repositories:
- open-jarvis/OpenJarvis (Apache-2.0): safe AST `calculator` (`safe_eval`) and `get_weather` tool design.
- SAGAR-TAMANG/friday-tony-stark-demo (MIT): `get_world_news` and `open_world_monitor` tools from `friday/tools/web.py`.
- Additional practical local personal-assistant tools: `convert_units`, `manage_notes`, and `clipboard_tool`.

All tools respect JARVIS's offline-first posture, zero-extra-dependency runtime,
no `shell=True` subprocess execution, and three-level permission model.
"""

from __future__ import annotations

import ast
import json
import math
import operator
import platform
import shutil
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agents import BaseAgentPlugin
from agents.utilities.ascii_draw_tool import run_ascii_draw
from mcp.tool_registry import ToolDefinition
from security.permission_manager import PermissionTier

_USER_AGENT = "JARVIS-LocalAssistant/1.0 (+http://127.0.0.1)"
_WORLD_MONITOR_URL = "https://www.worldmonitor.app/"

# ------------------------------------------------------------------
# OpenJarvis (Apache-2.0) Pattern: Safe AST Mathematical Evaluator
# ------------------------------------------------------------------

_BINARY_OPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS: dict[type[ast.unaryop], Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_MATH_FUNCS: dict[str, Any] = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "log": math.log,
    "log10": math.log10,
    "log2": math.log2,
    "exp": math.exp,
    "ceil": math.ceil,
    "floor": math.floor,
    "factorial": math.factorial,
    "radians": math.radians,
    "degrees": math.degrees,
}

_MATH_CONSTS: dict[str, float] = {
    "pi": math.pi,
    "e": math.e,
    "tau": math.tau,
}


def safe_eval_math(expression: str) -> float:
    """Safely evaluate a mathematical expression via Python AST without using eval()."""
    expr = (expression or "").strip()
    if not expr or len(expr) > 250:
        raise ValueError("Expression must be between 1 and 250 characters.")
    # Allow common human math notation like ^ for power and x/× for multiply
    normalized = expr.replace("^", "**").replace("×", "*").replace("÷", "/")
    tree = ast.parse(normalized, mode="eval")

    def _eval(node: ast.AST, depth: int = 0) -> float:
        if depth > 25:
            raise ValueError("Expression is too deeply nested.")
        if isinstance(node, ast.Expression):
            return _eval(node.body, depth + 1)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name):
            key = node.id.lower()
            if key in _MATH_CONSTS:
                return _MATH_CONSTS[key]
            raise ValueError(f"Unknown identifier '{node.id}'.")
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
            return float(_UNARY_OPS[type(node.op)](_eval(node.operand, depth + 1)))
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPS:
            left = _eval(node.left, depth + 1)
            right = _eval(node.right, depth + 1)
            if isinstance(node.op, ast.Pow) and abs(right) > 1000:
                raise ValueError("Exponent is too large.")
            return float(_BINARY_OPS[type(node.op)](left, right))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fname = node.func.id.lower()
            if fname not in _MATH_FUNCS:
                raise ValueError(f"Unsupported function '{node.func.id}'.")
            if node.keywords:
                raise ValueError("Keyword arguments are not supported in math expressions.")
            args = [_eval(a, depth + 1) for a in node.args]
            if fname == "factorial":
                if len(args) != 1 or args[0] < 0 or args[0] > 170 or int(args[0]) != args[0]:
                    raise ValueError("factorial() requires an integer between 0 and 170.")
                return float(math.factorial(int(args[0])))
            return float(_MATH_FUNCS[fname](*args))
        raise ValueError(f"Unsupported expression element: {type(node).__name__}")

    result = _eval(tree)
    if math.isnan(result) or math.isinf(result):
        raise ValueError("Expression evaluated to a non-finite number.")
    return result


# ------------------------------------------------------------------
# Offline Unit Converter
# ------------------------------------------------------------------

_UNIT_FACTORS: dict[str, tuple[str, float]] = {
    # Length -> meters
    "m": ("length", 1.0),
    "meter": ("length", 1.0),
    "meters": ("length", 1.0),
    "km": ("length", 1000.0),
    "kilometer": ("length", 1000.0),
    "kilometers": ("length", 1000.0),
    "cm": ("length", 0.01),
    "mm": ("length", 0.001),
    "mi": ("length", 1609.344),
    "mile": ("length", 1609.344),
    "miles": ("length", 1609.344),
    "ft": ("length", 0.3048),
    "foot": ("length", 0.3048),
    "feet": ("length", 0.3048),
    "in": ("length", 0.0254),
    "inch": ("length", 0.0254),
    "inches": ("length", 0.0254),
    "yd": ("length", 0.9144),
    "yard": ("length", 0.9144),
    "yards": ("length", 0.9144),
    # Mass -> kilograms
    "kg": ("mass", 1.0),
    "kilogram": ("mass", 1.0),
    "kilograms": ("mass", 1.0),
    "g": ("mass", 0.001),
    "gram": ("mass", 0.001),
    "grams": ("mass", 0.001),
    "mg": ("mass", 1e-6),
    "lb": ("mass", 0.45359237),
    "lbs": ("mass", 0.45359237),
    "pound": ("mass", 0.45359237),
    "pounds": ("mass", 0.45359237),
    "oz": ("mass", 0.028349523125),
    "ounce": ("mass", 0.028349523125),
    "ounces": ("mass", 0.028349523125),
    # Data -> bytes (binary IEC/common OS units)
    "b": ("data", 1.0),
    "byte": ("data", 1.0),
    "bytes": ("data", 1.0),
    "kb": ("data", 1024.0),
    "mb": ("data", 1024.0 ** 2),
    "gb": ("data", 1024.0 ** 3),
    "tb": ("data", 1024.0 ** 4),
    # Volume -> liters
    "l": ("volume", 1.0),
    "liter": ("volume", 1.0),
    "liters": ("volume", 1.0),
    "ml": ("volume", 0.001),
    "gal": ("volume", 3.785411784),
    "gallon": ("volume", 3.785411784),
    "gallons": ("volume", 3.785411784),
}

_TEMP_ALIASES: dict[str, str] = {
    "c": "c",
    "celsius": "c",
    "centigrade": "c",
    "f": "f",
    "fahrenheit": "f",
    "k": "k",
    "kelvin": "k",
}

_WMO_WEATHER_CODES: dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Foggy",
    48: "Rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    71: "Slight snow",
    73: "Moderate snow",
    75: "Heavy snow",
    80: "Rain showers",
    81: "Moderate rain showers",
    82: "Heavy rain showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Severe thunderstorm with hail",
}

_NEWS_FEEDS: dict[str, str] = {
    "world": "https://feeds.bbci.co.uk/news/world/rss.xml",
    "general": "https://feeds.bbci.co.uk/news/rss.xml",
    "tech": "https://feeds.bbci.co.uk/news/technology/rss.xml",
    "technology": "https://feeds.bbci.co.uk/news/technology/rss.xml",
    "science": "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml",
    "business": "https://feeds.bbci.co.uk/news/business/rss.xml",
    "india": "https://feeds.bbci.co.uk/news/world/asia/india/rss.xml",
}


def convert_unit_value(value: float, from_unit: str, to_unit: str) -> tuple[float, str]:
    """Convert numeric values across length, mass, data, volume, and temperature."""
    src = (from_unit or "").strip().lower().lstrip("°")
    dst = (to_unit or "").strip().lower().lstrip("°")
    if src in _TEMP_ALIASES and dst in _TEMP_ALIASES:
        s_t, d_t = _TEMP_ALIASES[src], _TEMP_ALIASES[dst]
        c = value if s_t == "c" else ((value - 32.0) * 5.0 / 9.0 if s_t == "f" else value - 273.15)
        out = c if d_t == "c" else (c * 9.0 / 5.0 + 32.0 if d_t == "f" else c + 273.15)
        return round(out, 4), "temperature"

    if src not in _UNIT_FACTORS or dst not in _UNIT_FACTORS:
        raise ValueError(f"Unsupported unit conversion from '{from_unit}' to '{to_unit}'.")
    src_cat, src_fac = _UNIT_FACTORS[src]
    dst_cat, dst_fac = _UNIT_FACTORS[dst]
    if src_cat != dst_cat:
        raise ValueError(f"Cannot convert {src_cat} ('{from_unit}') to {dst_cat} ('{to_unit}').")
    converted = (value * src_fac) / dst_fac
    return round(converted, 6), src_cat


def parse_rss_headlines(xml_bytes: bytes, limit: int = 5) -> list[dict[str, str]]:
    """Parse RSS 2.0 or Atom headline items cleanly with stdlib ElementTree."""
    items: list[dict[str, str]] = []
    root = ET.fromstring(xml_bytes)
    for item in root.findall(".//item")[: max(1, min(limit, 10))]:
        title = (item.findtext("title") or "").strip()
        desc = (item.findtext("description") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        if title:
            items.append({"title": title, "summary": desc[:220], "url": link, "published": pub})
    return items


class UtilitiesAgentPlugin(BaseAgentPlugin):
    """Registers OpenJarvis + Friday reference tools and local personal-assistant utilities."""

    def __init__(self, project_root: Path, internet_enabled: bool = True) -> None:
        self.project_root = project_root.resolve()
        self.enabled: bool = bool(internet_enabled)
        self.notes_path = self.project_root / "data" / "notes.json"

    def get_tools(self) -> list[ToolDefinition]:
        return [
            ToolDefinition(
                name="calculator",
                description="Safely evaluate mathematical expressions (OpenJarvis AST calculator).",
                parameters={"expression": {"type": "string", "required": True}},
                permission_tier=PermissionTier.READ_ONLY,
                source="openjarvis-adapted",
                handler=self._tool_calculator,
            ),
            ToolDefinition(
                name="get_weather",
                description="Fetch live current weather and temperature for any city (OpenJarvis weather tool, no API key required).",
                parameters={"location": {"type": "string", "required": True}},
                permission_tier=PermissionTier.READ_ONLY,
                source="openjarvis-adapted",
                handler=self._tool_get_weather,
            ),
            ToolDefinition(
                name="get_world_news",
                description="Fetch concise top world or topic news headlines (adapted from Friday friday/tools/web.py).",
                parameters={
                    "topic": {"type": "string", "required": False},
                    "limit": {"type": "integer", "required": False},
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="friday-adapted",
                handler=self._tool_get_world_news,
            ),
            ToolDefinition(
                name="open_world_monitor",
                description="Open the live World Monitor dashboard in the user's default browser (adapted from Friday friday/tools/web.py).",
                parameters={},
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="friday-adapted",
                handler=self._tool_open_world_monitor,
            ),
            ToolDefinition(
                name="convert_units",
                description="Convert values offline between length, weight, volume, data size, and temperature units.",
                parameters={
                    "value": {"type": "number", "required": True},
                    "from_unit": {"type": "string", "required": True},
                    "to_unit": {"type": "string", "required": True},
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="builtin",
                handler=self._tool_convert_units,
            ),
            ToolDefinition(
                name="manage_notes",
                description="Save, list, search, or remove quick local personal notes stored in data/notes.json.",
                parameters={
                    "action": {"type": "string", "required": True},
                    "text": {"type": "string", "required": False},
                    "query": {"type": "string", "required": False},
                    "note_id": {"type": "integer", "required": False},
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="builtin",
                handler=self._tool_manage_notes,
            ),
            ToolDefinition(
                name="clipboard_tool",
                description="Read or copy plain text to the local system clipboard.",
                parameters={
                    "action": {"type": "string", "required": True},
                    "text": {"type": "string", "required": False},
                },
                permission_tier=PermissionTier.REQUIRES_CONFIRMATION,
                source="builtin",
                handler=self._tool_clipboard,
            ),
            ToolDefinition(
                name="ascii_draw",
                description=(
                    "Create ASCII/Unicode boxes, filled boxes, aligned tables, tree diagrams, flowcharts, "
                    "and block banners (adapted from Nokse22/ascii-draw)."
                ),
                parameters={
                    "mode": {"type": "string", "required": True},
                    "text": {"type": "string", "required": False},
                    "style": {"type": "string", "required": False},
                    "direction": {"type": "string", "required": False},
                    "fill_char": {"type": "string", "required": False},
                    "divided": {"type": "string", "required": False},
                    "nodes": {"type": "array", "required": False},
                    "rows": {"type": "array", "required": False},
                },
                permission_tier=PermissionTier.READ_ONLY,
                source="ascii-draw-adapted",
                handler=self._tool_ascii_draw,
            ),
        ]

    # ------------------------------------------------------------------
    # HTTP Helper (mockable in unit tests)
    # ------------------------------------------------------------------

    def _http_get(self, url: str, timeout: float = 8.0) -> bytes:
        req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(256 * 1024)

    # ------------------------------------------------------------------
    # Tool Handlers
    # ------------------------------------------------------------------

    def _tool_calculator(self, args: dict[str, Any]) -> dict[str, Any]:
        expr = str(args.get("expression") or "").strip()
        val = safe_eval_math(expr)
        pretty = str(int(val)) if val.is_integer() else f"{val:.8g}"
        return {
            "source_type": "local_system",
            "expression": expr,
            "result": int(val) if val.is_integer() else val,
            "formatted": pretty,
            "detail": f"{expr} = {pretty}",
        }

    def _tool_get_weather(self, args: dict[str, Any]) -> dict[str, Any]:
        location = str(args.get("location") or "").strip()
        if not location:
            raise ValueError("Please specify a city or location for weather.")
        if not self.enabled:
            return {
                "source_type": "online",
                "online": False,
                "location": location,
                "detail": "Online tools are disabled in Settings. Enable internet search to check live weather.",
            }
        try:
            geo_q = urllib.parse.urlencode({"name": location, "count": 1, "language": "en", "format": "json"})
            geo_raw = self._http_get(f"https://geocoding-api.open-meteo.com/v1/search?{geo_q}")
            geo_data = json.loads(geo_raw.decode("utf-8", errors="replace"))
            results = geo_data.get("results") or []
            if not results:
                return {
                    "source_type": "online",
                    "online": True,
                    "location": location,
                    "detail": f"Could not find weather coordinates for '{location}'.",
                }
            place = results[0]
            lat, lon = place["latitude"], place["longitude"]
            place_name = place.get("name") or location
            country = place.get("country") or ""
            label = f"{place_name}, {country}" if country else place_name

            wx_q = urllib.parse.urlencode(
                {
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
                    "timezone": "auto",
                }
            )
            wx_raw = self._http_get(f"https://api.open-meteo.com/v1/forecast?{wx_q}")
            wx_data = json.loads(wx_raw.decode("utf-8", errors="replace"))
            cur = wx_data.get("current") or {}
            temp_c = cur.get("temperature_2m")
            feels_c = cur.get("apparent_temperature")
            humidity = cur.get("relative_humidity_2m")
            wind = cur.get("wind_speed_10m")
            code = int(cur.get("weather_code", -1))
            condition = _WMO_WEATHER_CODES.get(code, "Current conditions")

            detail = f"{label}: {condition}, {temp_c}°C (feels like {feels_c}°C), humidity {humidity}%, wind {wind} km/h."
            return {
                "source_type": "online",
                "online": True,
                "location": label,
                "condition": condition,
                "temperature_c": temp_c,
                "feels_like_c": feels_c,
                "humidity_percent": humidity,
                "wind_kmh": wind,
                "detail": detail,
            }
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            return {
                "source_type": "online",
                "online": False,
                "location": location,
                "detail": f"Could not fetch live weather for {location}: {exc}",
            }

    def _tool_get_world_news(self, args: dict[str, Any]) -> dict[str, Any]:
        topic = str(args.get("topic") or "world").strip().lower()
        limit = max(1, min(int(args.get("limit") or 5), 8))
        if not self.enabled:
            return {
                "source_type": "online",
                "online": False,
                "topic": topic,
                "headlines": [],
                "detail": "Online tools are disabled in Settings. Enable internet search to fetch live news.",
            }

        feed_url = _NEWS_FEEDS.get(topic)
        if not feed_url:
            q = urllib.parse.quote_plus(topic)
            feed_url = f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"

        try:
            raw_xml = self._http_get(feed_url, timeout=8.0)
            headlines = parse_rss_headlines(raw_xml, limit=limit)
            if not headlines:
                return {
                    "source_type": "online",
                    "online": True,
                    "topic": topic,
                    "headlines": [],
                    "detail": f"No headlines were returned for '{topic}'.",
                }
            short_lines = [f"{idx}. {h['title']}" for idx, h in enumerate(headlines, start=1)]
            return {
                "source_type": "online",
                "online": True,
                "topic": topic,
                "headlines": headlines,
                "detail": f"Top {topic} headlines: " + " ".join(short_lines),
            }
        except (urllib.error.URLError, TimeoutError, OSError, ET.ParseError) as exc:
            return {
                "source_type": "online",
                "online": False,
                "topic": topic,
                "headlines": [],
                "detail": f"Could not fetch live news right now: {exc}",
            }

    def _tool_open_world_monitor(self, _args: dict[str, Any]) -> dict[str, Any]:
        opened = webbrowser.open(_WORLD_MONITOR_URL, new=2)
        return {
            "source_type": "desktop_action",
            "opened": bool(opened),
            "url": _WORLD_MONITOR_URL,
            "detail": "Opened World Monitor in your browser." if opened else "Could not open World Monitor.",
        }

    def _tool_convert_units(self, args: dict[str, Any]) -> dict[str, Any]:
        value = float(args.get("value"))
        from_u = str(args.get("from_unit") or "").strip()
        to_u = str(args.get("to_unit") or "").strip()
        converted, category = convert_unit_value(value, from_u, to_u)
        val_str = str(int(value)) if value.is_integer() else f"{value:g}"
        out_str = str(int(converted)) if float(converted).is_integer() else f"{converted:.6g}"
        return {
            "source_type": "local_system",
            "category": category,
            "input": value,
            "from_unit": from_u,
            "to_unit": to_u,
            "result": converted,
            "detail": f"{val_str} {from_u} is {out_str} {to_u}.",
        }

    def _load_notes(self) -> list[dict[str, Any]]:
        if not self.notes_path.exists():
            return []
        try:
            data = json.loads(self.notes_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _save_notes(self, notes: list[dict[str, Any]]) -> None:
        self.notes_path.parent.mkdir(parents=True, exist_ok=True)
        self.notes_path.write_text(json.dumps(notes, indent=2, ensure_ascii=False), encoding="utf-8")

    def _tool_manage_notes(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "list").strip().lower()
        notes = self._load_notes()

        if action == "add":
            text = str(args.get("text") or "").strip()
            if not text:
                raise ValueError("Note text cannot be empty.")
            next_id = max((int(n.get("id", 0)) for n in notes), default=0) + 1
            entry = {
                "id": next_id,
                "text": text,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            notes.append(entry)
            self._save_notes(notes)
            return {
                "source_type": "local_system",
                "action": "add",
                "note": entry,
                "count": len(notes),
                "detail": f"Saved note #{next_id}: {text}",
            }

        if action == "delete":
            note_id = args.get("note_id")
            if note_id is None:
                raise ValueError("note_id is required to delete a note.")
            nid = int(note_id)
            remaining = [n for n in notes if int(n.get("id", -1)) != nid]
            if len(remaining) == len(notes):
                return {
                    "source_type": "local_system",
                    "action": "delete",
                    "deleted": False,
                    "detail": f"Note #{nid} was not found.",
                }
            self._save_notes(remaining)
            return {
                "source_type": "local_system",
                "action": "delete",
                "deleted": True,
                "note_id": nid,
                "detail": f"Deleted note #{nid}.",
            }

        if action == "search":
            q = str(args.get("query") or args.get("text") or "").strip().lower()
            matches = [n for n in notes if q in str(n.get("text", "")).lower()]
            summary = "; ".join(f"#{n['id']} {n['text']}" for n in matches[:8])
            return {
                "source_type": "local_system",
                "action": "search",
                "notes": matches,
                "count": len(matches),
                "detail": f"Found {len(matches)} matching note(s): {summary}" if matches else "No matching notes found.",
            }

        # Default: list
        summary = "; ".join(f"#{n['id']} {n['text']}" for n in notes[-10:])
        return {
            "source_type": "local_system",
            "action": "list",
            "notes": notes,
            "count": len(notes),
            "detail": f"You have {len(notes)} note(s): {summary}" if notes else "You have no saved notes yet.",
        }

    def _tool_clipboard(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "read").strip().lower()
        sys_name = platform.system()

        if action == "read":
            text = ""
            if sys_name == "Windows" and shutil.which("powershell"):
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                    shell=False,
                )
                if res.returncode == 0:
                    text = res.stdout.strip()
            else:
                try:
                    import tkinter as tk

                    root = tk.Tk()
                    root.withdraw()
                    text = str(root.clipboard_get() or "").strip()
                    root.destroy()
                except Exception:
                    text = ""
            preview = text[:300]
            return {
                "source_type": "local_system",
                "action": "read",
                "text": preview,
                "empty": not bool(preview),
                "detail": f"Clipboard contains: {preview}" if preview else "Your clipboard is currently empty.",
            }

        if action == "write":
            to_copy = str(args.get("text") or "")
            if not to_copy:
                raise ValueError("Text to copy cannot be empty.")
            copied = False
            if sys_name == "Windows" and shutil.which("clip"):
                res = subprocess.run(
                    ["clip"],
                    input=to_copy,
                    text=True,
                    timeout=5,
                    check=False,
                    shell=False,
                )
                copied = res.returncode == 0
            else:
                try:
                    import tkinter as tk

                    root = tk.Tk()
                    root.withdraw()
                    root.clipboard_clear()
                    root.clipboard_append(to_copy)
                    root.update()
                    root.destroy()
                    copied = True
                except Exception:
                    copied = False
            return {
                "source_type": "desktop_action",
                "action": "write",
                "copied": copied,
                "detail": "Copied text to your clipboard." if copied else "Clipboard write is unavailable on this display session.",
            }

        raise ValueError(f"Unsupported clipboard action '{action}'. Use 'read' or 'write'.")

    def _tool_ascii_draw(self, args: dict[str, Any]) -> dict[str, Any]:
        return run_ascii_draw(args)
