"""Lightweight synchronous event bus decoupling Jarvis subsystems."""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

EventHandler = Callable[["JarvisEvent"], None]


@dataclass(frozen=True)
class JarvisEvent:
    name: str
    payload: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )


class EventManager:
    """Pub/sub event manager for lifecycle, tool, and response notifications."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._subscribers: dict[str, list[EventHandler]] = defaultdict(list)
        self._logger = logger or logging.getLogger("jarvis.events")

    def subscribe(self, event_name: str, handler: EventHandler) -> None:
        if handler not in self._subscribers[event_name]:
            self._subscribers[event_name].append(handler)

    def unsubscribe(self, event_name: str, handler: EventHandler) -> None:
        if handler in self._subscribers[event_name]:
            self._subscribers[event_name].remove(handler)

    def emit(self, event_name: str, payload: dict[str, Any] | None = None) -> JarvisEvent:
        event = JarvisEvent(name=event_name, payload=dict(payload or {}))
        for handler in list(self._subscribers.get(event_name, ())):
            try:
                handler(event)
            except Exception as exc:
                self._logger.error("Event handler error for '%s': %s", event_name, exc)
        return event
