"""Declarative tool registry used by the autonomous agent."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Tool:
    """One callable capability exposed to the language model."""

    name: str
    description: str
    handler: Callable[..., str]
    dangerous: bool = False


class ToolRegistry:
    """Map tool names to handlers and execute validated calls."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(
        self,
        name: str,
        description: str,
        handler: Callable[..., str],
        *,
        dangerous: bool = False,
    ) -> None:
        cleaned = name.strip()
        if not cleaned:
            raise ValueError("Tool name cannot be empty")
        if cleaned in self._tools:
            raise ValueError(f"Tool '{cleaned}' is already registered")
        if not callable(handler):
            raise TypeError("Tool handler must be callable")
        self._tools[cleaned] = Tool(
            name=cleaned,
            description=description.strip(),
            handler=handler,
            dangerous=dangerous,
        )

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tools))

    def describe(self) -> str:
        return "\n".join(f"- {tool.name}: {tool.description}" for tool in self._tools.values())

    def execute(self, name: str, args: dict[str, Any] | None = None) -> str:
        tool = self._tools.get(name)
        if tool is None:
            available = ", ".join(self.names()) or "none"
            raise KeyError(f"Unknown tool '{name}'. Available: {available}")
        payload = args or {}
        if not isinstance(payload, dict):
            raise TypeError("Tool arguments must be a JSON object")
        result = tool.handler(**payload)
        return "" if result is None else str(result)

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)
