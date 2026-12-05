"""Voice processing: wake word, STT, TTS."""

from __future__ import annotations

from .wake_word import WakeWordDetector, PorcupineWakeWord

__all__ = ["WakeWordDetector", "PorcupineWakeWord"]