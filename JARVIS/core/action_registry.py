"""Action registry mapping orchestrator commands and internal capabilities."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

ActionHandler = Callable[[list[str]], str]


@dataclass(frozen=True)
class RegisteredAction:
    name: str
    description: str
    handler: ActionHandler


class ActionRegistry:
    """Maintains named slash commands and orchestrator actions."""

    def __init__(self) -> None:
        self._actions: dict[str, RegisteredAction] = {}

    def register(self, name: str, description: str, handler: ActionHandler) -> None:
        key = name.lower().strip()
        self._actions[key] = RegisteredAction(name=key, description=description, handler=handler)

    def get(self, name: str) -> RegisteredAction | None:
        return self._actions.get(name.lower().strip())

    def list_actions(self) -> list[RegisteredAction]:
        return list(self._actions.values())
