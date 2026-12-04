"""Speech recognition and synthesis with a graceful text-only fallback."""

from __future__ import annotations

import logging
import threading
from typing import Any

try:
    import pyttsx3
except ImportError:
    pyttsx3 = None

try:
    import speech_recognition as sr
except ImportError:
    sr = None

logger = logging.getLogger(__name__)


class VoiceEngine:
    """Coordinate microphone capture and text-to-speech output.

    Args:
        language: BCP-47 language tag used by the recognizer and voice picker.
        rate: Speech rate in words per minute.
        listen_timeout: Seconds to wait for speech to start.
        phrase_time_limit: Maximum seconds captured for a single phrase.
    """

    def __init__(
        self,
        *,
        language: str = "es-ES",
        rate: int = 175,
        listen_timeout: float = 6.0,
        phrase_time_limit: float = 12.0,
    ) -> None:
        self._language = language
        self._rate = rate
        self._listen_timeout = listen_timeout
        self._phrase_time_limit = phrase_time_limit
        self._recognizer: Any = None
        self._tts_engine: Any = None
        self._tts_lock = threading.RLock()
        if sr is not None:
            recognizer = sr.Recognizer()
            recognizer.energy_threshold = 300
            recognizer.dynamic_energy_threshold = True
            recognizer.pause_threshold = 0.8
            self._recognizer = recognizer

    @property
    def can_speak(self) -> bool:
        """Whether a text-to-speech backend is installed."""
        return pyttsx3 is not None

    @property
    def can_listen(self) -> bool:
        """Whether a speech recognition backend is installed."""
        return sr is not None

    def has_microphone(self) -> bool:
        """Return True when the recognition backend exposes an input device."""
        if sr is None:
            return False
        try:
            return bool(sr.Microphone.list_microphone_names())
        except (AttributeError, OSError) as exc:
            logger.warning("No microphone is available: %s", exc)
            return False

    def listen(self) -> str | None:
        """Capture one phrase and return its transcription, or None on failure."""
        if sr is None or self._recognizer is None:
            logger.warning("Speech recognition is not installed, falling back to text input")
            return None
        try:
            with sr.Microphone() as source:
                self._recognizer.adjust_for_ambient_noise(source, duration=0.35)
                audio = self._recognizer.listen(
                    source,
                    timeout=self._listen_timeout,
                    phrase_time_limit=self._phrase_time_limit,
                )
        except (AttributeError, OSError) as exc:
            logger.warning("Microphone capture failed: %s", exc)
            return None
        except sr.WaitTimeoutError:
            logger.info("No speech detected before the listening timeout")
            return None

        try:
            transcription = self._recognizer.recognize_google(audio, language=self._language)
        except sr.UnknownValueError:
            logger.info("Speech could not be understood")
            return None
        except sr.RequestError as exc:
            logger.error("Speech recognition service rejected the request: %s", exc)
            return None

        cleaned = str(transcription).strip()
        return cleaned or None

    def speak(self, text: str) -> bool:
        """Speak the given text and return whether synthesis succeeded."""
        if not text.strip():
            return False
        if pyttsx3 is None:
            logger.warning("Speech synthesis is not installed")
            return False

        with self._tts_lock:
            engine = self._ensure_tts_engine()
            if engine is None:
                return False
            try:
                engine.say(text)
                engine.runAndWait()
                return True
            except RuntimeError as exc:
                logger.warning("Speech synthesis runtime error: %s", exc)
                self._tts_engine = None
                return False
            except Exception:
                logger.exception("Speech synthesis failed unexpectedly")
                self._tts_engine = None
                return False

    def _ensure_tts_engine(self) -> Any:
        if self._tts_engine is not None:
            return self._tts_engine
        try:
            engine = pyttsx3.init()
        except Exception:
            logger.exception("Text-to-speech engine could not be initialized")
            return None
        engine.setProperty("rate", self._rate)
        self._select_voice(engine)
        self._tts_engine = engine
        return engine

    def _select_voice(self, engine: Any) -> None:
        language_prefix = self._language.split("-")[0].lower()
        try:
            voices = engine.getProperty("voices") or []
        except Exception:
            logger.warning("Could not enumerate text-to-speech voices")
            return
        for voice in voices:
            voice_id = str(getattr(voice, "id", ""))
            languages = [str(item).lower() for item in (getattr(voice, "languages", None) or [])]
            if language_prefix in voice_id.lower() or any(language_prefix in item for item in languages):
                engine.setProperty("voice", voice_id)
                return
