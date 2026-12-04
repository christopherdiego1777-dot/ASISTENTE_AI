"""Strict plugin contract shared by every ASISTENTE_AI extension."""

from __future__ import annotations

import inspect
import re
import unicodedata
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar


def normalize_text(value: str) -> str:
    """Lowercase text and remove diacritics for trigger matching."""
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(without_marks.split())


@dataclass(frozen=True, slots=True)
class PluginResult:
    """Outcome returned by a plugin after handling a query."""

    plugin: str
    success: bool
    message: str


class BasePlugin(ABC):
    """Base class for local capabilities discovered at runtime.

    Subclasses must define non-empty ``name``, ``description`` and ``triggers``
    class attributes. Lower ``priority`` values are resolved first when more
    than one plugin matches the same query.
    """

    name: ClassVar[str] = ""
    description: ClassVar[str] = ""
    triggers: ClassVar[tuple[str, ...]] = ()
    priority: ClassVar[int] = 100

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        if inspect.isabstract(cls):
            return
        missing = [field for field in ("name", "description", "triggers") if not getattr(cls, field, None)]
        if missing:
            raise TypeError(f"{cls.__name__} must define non-empty class attributes: {', '.join(missing)}")
        if not isinstance(cls.triggers, tuple) or not all(
            isinstance(item, str) and item.strip() for item in cls.triggers
        ):
            raise TypeError(f"{cls.__name__}.triggers must be a non-empty tuple of strings")

    def match_score(self, query: str) -> int:
        """Return a relevance score for the query, where zero means no match."""
        normalized = normalize_text(query)
        if not normalized:
            return 0
        best = 0
        for trigger in self.triggers:
            candidate = normalize_text(trigger)
            if candidate and re.search(rf"(?<!\w){re.escape(candidate)}(?!\w)", normalized):
                best = max(best, len(candidate))
        return best

    def matches(self, query: str) -> bool:
        """Whether any declared trigger appears in the query."""
        return self.match_score(query) > 0

    @abstractmethod
    def execute(self, query: str) -> PluginResult:
        """Handle the query and return a structured result."""
        raise NotImplementedError
