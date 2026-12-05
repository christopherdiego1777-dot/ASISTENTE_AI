"""Desktop HUD widgets for ASISTENTE_AI."""

from __future__ import annotations

from .input_buffer import TextBuffer
from .orb import FRAME_COUNT, OrbState, color_for, frame_rate, pulse_for, spin_for

__all__ = [
    "FRAME_COUNT",
    "OrbState",
    "TextBuffer",
    "color_for",
    "frame_rate",
    "pulse_for",
    "spin_for",
]
