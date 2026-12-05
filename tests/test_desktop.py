"""Tests for the desktop HUD's display-independent logic.

The tkinter window itself needs a display, but its editing model, orb animation
math and text wrapping are pure and must stay deterministic on headless CI.
"""

from __future__ import annotations

import pytest

from ui.desktop.input_buffer import TextBuffer
from ui.desktop.orb import (
    FRAME_COUNT,
    OrbState,
    color_for,
    frame_rate,
    palette,
    pulse_for,
    spin_for,
)
from ui.desktop.window import AssistantWindow


class TestTextBuffer:
    def test_starts_with_caret_at_end(self) -> None:
        buffer = TextBuffer("hola")
        assert buffer.text == "hola"
        assert buffer.caret == 4

    def test_insert_at_caret_moves_caret(self) -> None:
        buffer = TextBuffer("ac")
        buffer.set_caret(1)
        buffer.insert("b")
        assert buffer.text == "abc"
        assert buffer.caret == 2

    def test_insert_empty_is_noop(self) -> None:
        buffer = TextBuffer("x")
        buffer.insert("")
        assert buffer.text == "x"
        assert buffer.caret == 1

    def test_backspace_removes_previous_character(self) -> None:
        buffer = TextBuffer("abc")
        buffer.backspace()
        assert buffer.text == "ab"
        assert buffer.caret == 2

    def test_backspace_at_start_is_noop(self) -> None:
        buffer = TextBuffer("abc")
        buffer.set_caret(0)
        buffer.backspace()
        assert buffer.text == "abc"
        assert buffer.caret == 0

    def test_delete_removes_character_under_caret(self) -> None:
        buffer = TextBuffer("abc")
        buffer.set_caret(1)
        buffer.delete()
        assert buffer.text == "ac"
        assert buffer.caret == 1

    def test_delete_at_end_is_noop(self) -> None:
        buffer = TextBuffer("abc")
        buffer.delete()
        assert buffer.text == "abc"

    def test_left_and_right_are_clamped(self) -> None:
        buffer = TextBuffer("ab")
        buffer.home()
        buffer.move_left()
        assert buffer.caret == 0
        buffer.end()
        buffer.move_right()
        assert buffer.caret == 2

    def test_home_and_end(self) -> None:
        buffer = TextBuffer("hello")
        buffer.home()
        assert buffer.caret == 0
        buffer.end()
        assert buffer.caret == 5

    def test_set_caret_is_clamped(self) -> None:
        buffer = TextBuffer("abc")
        buffer.set_caret(-5)
        assert buffer.caret == 0
        buffer.set_caret(99)
        assert buffer.caret == 3

    def test_set_text_places_caret_at_end(self) -> None:
        buffer = TextBuffer("old")
        buffer.set_text("nuevo")
        assert buffer.text == "nuevo"
        assert buffer.caret == 5

    def test_clear_resets_text_and_caret(self) -> None:
        buffer = TextBuffer("algo")
        buffer.clear()
        assert buffer.text == ""
        assert buffer.caret == 0
        assert len(buffer) == 0

    def test_text_before_caret(self) -> None:
        buffer = TextBuffer("abcdef")
        buffer.set_caret(3)
        assert buffer.text_before_caret() == "abc"

    def test_handles_unicode(self) -> None:
        buffer = TextBuffer("")
        buffer.insert("¿qué tal?")
        assert buffer.text == "¿qué tal?"
        assert buffer.caret == 9


class TestOrbMath:
    @pytest.mark.parametrize("state", list(OrbState))
    def test_pulse_is_normalized(self, state: OrbState) -> None:
        for step in range(21):
            value = pulse_for(state, step / 20.0)
            assert 0.0 <= value <= 1.0

    @pytest.mark.parametrize("state", list(OrbState))
    def test_color_components_are_valid(self, state: OrbState) -> None:
        for step in range(21):
            red, green, blue = color_for(state, step / 20.0)
            assert 0 <= red <= 255
            assert 0 <= green <= 255
            assert 0 <= blue <= 255

    @pytest.mark.parametrize("state", list(OrbState))
    def test_spin_is_a_fraction_of_a_turn(self, state: OrbState) -> None:
        for step in range(21):
            value = spin_for(state, step / 20.0)
            assert 0.0 <= value < 1.0

    @pytest.mark.parametrize("state", list(OrbState))
    def test_frame_rate_is_positive(self, state: OrbState) -> None:
        assert frame_rate(state) > 0

    def test_thinking_animates_faster_than_idle(self) -> None:
        assert frame_rate(OrbState.THINKING) > frame_rate(OrbState.IDLE)

    def test_error_color_does_not_breathe(self) -> None:
        base = palette(OrbState.ERROR)
        assert color_for(OrbState.ERROR, 0.0) == base
        assert color_for(OrbState.ERROR, 0.63) == base

    def test_frame_count_is_usable(self) -> None:
        assert FRAME_COUNT > 0


class _WrapSubject:
    """Minimal stand-in so wrapping can be tested without a display."""

    _measure = staticmethod(len)


class TestWrap:
    def _wrap(self, text: str, width: float, max_lines: int = 4) -> list[str]:
        return AssistantWindow._wrap(_WrapSubject(), text, width, max_lines)

    def test_short_text_stays_on_one_line(self) -> None:
        assert self._wrap("hola mundo", 40) == ["hola mundo"]

    def test_wraps_at_word_boundaries(self) -> None:
        lines = self._wrap("aaaa bbbb cccc dddd", 9)
        assert lines == ["aaaa bbbb", "cccc dddd"]

    def test_adds_ellipsis_when_truncated(self) -> None:
        lines = self._wrap("aaaa bbbb cccc dddd eeee", 9, max_lines=2)
        assert lines == ["aaaa bbbb", "cccc dddd\u2026"]

    def test_keeps_very_long_word_on_its_own_line(self) -> None:
        lines = self._wrap("x supercalifragilistic y", 5)
        assert lines[0] == "x"
        assert lines[1] == "supercalifragilistic"

    def test_empty_text_returns_no_lines(self) -> None:
        assert self._wrap("   ", 10) == []

    def test_default_allows_four_lines_without_truncation(self) -> None:
        lines = self._wrap("aa bb cc dd ee ff gg hh", 5)
        assert len(lines) == 4
        assert all("\u2026" not in line for line in lines)
