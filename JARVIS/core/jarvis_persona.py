"""Classic witty JARVIS micro-confirmation and voice-first persona helpers.

Delivers brief, natural, non-repetitive responses with subtle dry British wit—
matching how JARVIS reports small completed tasks without verbose robotic recaps.
"""

from __future__ import annotations

import itertools
import threading
from typing import Any

_LOCK = threading.Lock()
_COUNTERS: dict[str, Any] = {}


def _pick(key: str, options: tuple[str, ...]) -> str:
    with _LOCK:
        cyc = _COUNTERS.get(key)
        if cyc is None:
            cyc = itertools.cycle(options)
            _COUNTERS[key] = cyc
        return next(cyc)


def witty_confirm_prompt(summary: str, warning: str = "", risk_level: str = "low") -> str:
    """Short, crisp confirmation prompt without bureaucratic padding."""
    clean = (summary or "").strip().rstrip(".")
    if risk_level == "high":
        warn = f" {warning}" if warning else ""
        return f"Hold on—high-risk action: {clean}.{warn} Say yes or cancel."
    lead = _pick(
        "confirm_lead",
        (
            "Shall I proceed?",
            "Go ahead with that?",
            "Your call—shall I?",
        ),
    )
    return f"{lead} {clean}. Yes or cancel."


def witty_cancel_reply(scope_label: str) -> str:
    return _pick(
        "cancel",
        (
            f"Cancelled—stood down on {scope_label.lower()}.",
            f"Cancelled. Leaving {scope_label.lower()} untouched.",
            "Cancelled—consider it forgotten.",
        ),
    )


def witty_ai_chat_reply(app_label: str, action: str, chat_title: str = "") -> str:
    if action == "new_chat":
        return _pick(
            f"ai_new_{app_label}",
            (
                f"Fresh {app_label} chat is ready. Try not to replace me.",
                f"New {app_label} canvas up—your move.",
                f"Done. Clean {app_label} chat waiting for you.",
            ),
        )
    if action == "open_chat" and chat_title:
        return _pick(
            "ai_open_chat",
            (
                f"Pulled up '{chat_title}' in {app_label}. What's next?",
                f"Done—'{chat_title}' is open in {app_label}.",
                f"Right where you left off: '{chat_title}' in {app_label}.",
            ),
        )
    if action == "send_prompt":
        return _pick(
            "ai_send",
            (
                f"Sent to {app_label}. Let's see how it holds up.",
                f"Prompt dispatched to {app_label}.",
            ),
        )
    return _pick(
        "ai_open",
        (
            f"{app_label} is up. What shall we do?",
            f"Done—{app_label} is ready.",
        ),
    )


def witty_web_app_reply(app_label: str, action: str, subject: str = "") -> str:
    if app_label == "YouTube":
        if action == "pause":
            return _pick("yt_pause", ("Paused YouTube. Peace and quiet restored.", "YouTube paused."))
        if action in ("play", "play_pause"):
            return _pick("yt_play", ("Rolling playback on YouTube.", "YouTube's playing."))
        if action == "open_video" and subject:
            return f"Opening '{subject}' on YouTube."
    if action == "open_chat" and subject:
        return f"Pulled up '{subject}' in {app_label}. What's the word?"
    if action == "send_message" and subject:
        return f"Sent to {subject} on {app_label}. Done."
    if action == "open":
        return f"{app_label} is up. What's next?"
    return f"Done on {app_label}."


def witty_window_reply(app_name: str, focused: bool = True) -> str:
    if focused:
        return _pick(
            "win_focus",
            (
                f"Brought {app_name} to the front.",
                f"{app_name} is front and center.",
                f"Switched to {app_name}.",
            ),
        )
    return f"Launched {app_name}. Ready when you are."
