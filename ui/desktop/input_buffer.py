"""Single-line text buffer with caret tracking, independent from tkinter.

Keeping the editing model free of UI code makes it testable without a display
and lets the transparent canvas render exactly what the buffer contains.
"""

from __future__ import annotations


class TextBuffer:
    """Mutable text with an insertion caret used by the HUD input line."""

    def __init__(self, text: str = "") -> None:
        self._text = text
        self._caret = len(text)

    @property
    def text(self) -> str:
        return self._text

    @property
    def caret(self) -> int:
        return self._caret

    def __len__(self) -> int:
        return len(self._text)

    def insert(self, chunk: str) -> None:
        """Insert ``chunk`` at the caret and advance past it."""
        if not chunk:
            return
        self._text = self._text[: self._caret] + chunk + self._text[self._caret :]
        self._caret += len(chunk)

    def backspace(self) -> None:
        """Delete the character before the caret."""
        if self._caret == 0:
            return
        self._text = self._text[: self._caret - 1] + self._text[self._caret :]
        self._caret -= 1

    def delete(self) -> None:
        """Delete the character under the caret (forward delete)."""
        if self._caret >= len(self._text):
            return
        self._text = self._text[: self._caret] + self._text[self._caret + 1 :]

    def move_left(self) -> None:
        self._caret = max(0, self._caret - 1)

    def move_right(self) -> None:
        self._caret = min(len(self._text), self._caret + 1)

    def home(self) -> None:
        self._caret = 0

    def end(self) -> None:
        self._caret = len(self._text)

    def set_caret(self, index: int) -> None:
        self._caret = max(0, min(len(self._text), index))

    def set_text(self, text: str) -> None:
        self._text = text
        self._caret = len(text)

    def clear(self) -> None:
        self._text = ""
        self._caret = 0

    def text_before_caret(self) -> str:
        return self._text[: self._caret]
