"""Animation math for the assistant orb.

This module intentionally has no tkinter or Pillow imports so the animation
contract can be unit-tested on any platform, including headless CI.
"""

from __future__ import annotations

import math
from enum import Enum

# Number of distinct rendered frames cached per state.
FRAME_COUNT = 48


class OrbState(str, Enum):
    """Visual state of the orb, mirrored by the status caption."""

    IDLE = "idle"
    THINKING = "thinking"
    RESPONDING = "responding"
    ERROR = "error"


_PALETTE: dict[OrbState, tuple[int, int, int]] = {
    OrbState.IDLE: (86, 182, 255),
    OrbState.THINKING: (128, 126, 255),
    OrbState.RESPONDING: (64, 235, 190),
    OrbState.ERROR: (255, 96, 120),
}

# Relative animation speed. Thinking must feel the most active.
_SPEED: dict[OrbState, float] = {
    OrbState.IDLE: 0.18,
    OrbState.THINKING: 1.0,
    OrbState.RESPONDING: 0.55,
    OrbState.ERROR: 0.25,
}

_FPS: dict[OrbState, float] = {
    OrbState.IDLE: 14.0,
    OrbState.THINKING: 30.0,
    OrbState.RESPONDING: 24.0,
    OrbState.ERROR: 18.0,
}


def palette(state: OrbState) -> tuple[int, int, int]:
    """Return the base RGB color for ``state``."""
    return _PALETTE[state]


def pulse_for(state: OrbState, phase: float) -> float:
    """Return a breathing value in ``[0, 1]`` for a normalized ``phase``."""
    phase = phase % 1.0
    if state is OrbState.THINKING:
        # Double wave: the thinking orb breathes noticeably faster.
        return 0.5 + 0.5 * math.sin(4.0 * math.pi * phase)
    return 0.5 + 0.5 * math.sin(2.0 * math.pi * phase)


def color_for(state: OrbState, phase: float) -> tuple[int, int, int]:
    """Return the breathing RGB color for ``state`` at ``phase``."""
    red, green, blue = _PALETTE[state]
    if state is OrbState.ERROR:
        return red, green, blue
    breath = 0.90 + 0.10 * pulse_for(state, phase)
    return (
        min(255, int(red * breath)),
        min(255, int(green * breath)),
        min(255, int(blue * breath)),
    )


def spin_for(state: OrbState, phase: float) -> float:
    """Return the ring rotation as a fraction of a full turn in ``[0, 1)``."""
    return (phase * _SPEED[state]) % 1.0


def frame_rate(state: OrbState) -> float:
    """Return the animation rate (frames per second) used for ``state``."""
    return _FPS[state]
