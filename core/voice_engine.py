"""Speech recognition and natural text-to-speech with graceful fallbacks.

Preferred engine is ``edge-tts`` (Microsoft neural voices) played through
``pygame``. When either is unavailable or offline, the older SAPI/pyttsx3 engine
is used so the assistant can always speak.
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import re
import tempfile
import threading
from pathlib import Path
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

_FENCED_CODE = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`]*)`")
_MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_URL = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_HTML_TAG = re.compile(r"<[^>]+>")
_MARKDOWN_SYMBOLS = re.compile(r"[*_~#>|]+")
_BULLET = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+", re.MULTILINE)
_SPACES = re.compile(r"\s+")

_EDGE_VOICES = {
    "es-es": "es-ES-AlvaroNeural",
    "es-mx": "es-MX-JorgeNeural",
    "es-ar": "es-AR-TomasNeural",
    "es-co": "es-CO-GonzaloNeural",
    "en-us": "en-US-GuyNeural",
    "en-gb": "en-GB-RyanNeural",
    "pt-br": "pt-BR-AntonioNeural",
    "fr-fr": "fr-FR-HenriNeural",
}
_DEFAULT_VOICE = "es-ES-AlvaroNeural"
_MAX_SPEECH_CHARS = 1200


def prepare_speech(text: str, *, limit: int = _MAX_SPEECH_CHARS) -> str:
    """Clean model output so speech does not read markdown, URLs or code."""
    if not text:
        return ""
    cleaned = _FENCED_CODE.sub(" ", text)
    cleaned = _INLINE_CODE.sub(r"\1", cleaned)
    cleaned = _MARKDOWN_LINK.sub(r"\1", cleaned)
    cleaned = _URL.sub(" ", cleaned)
    cleaned = _HTML_TAG.sub(" ", cleaned)
    cleaned = _BULLET.sub("", cleaned)
    cleaned = _MARKDOWN_SYMBOLS.sub(" ", cleaned)
    cleaned = _SPACES.sub(" ", cleaned).strip()
    if len(cleaned) <= limit:
        return cleaned
    cut = cleaned.rfind(".", 0, limit)
    if cut < limit * 0.6:
        cut = cleaned.rfind(" ", 0, limit)
    if cut <= 0:
        cut = limit
    return cleaned[:cut].rstrip() + "…"


def voice_for_language(language: str) -> str:
    """Return the best neural voice identifier for a BCP-47 language tag."""
    normalized = language.strip().lower().replace("_", "-")
    if normalized in _EDGE_VOICES:
        return _EDGE_VOICES[normalized]
    prefix = normalized.split("-")[0]
    for tag, voice in _EDGE_VOICES.items():
        if tag.split("-")[0] == prefix:
            return voice
    return _DEFAULT_VOICE


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


class VoiceEngine:
    """Coordinate microphone capture and text-to-speech output.

    Args:
        language: BCP-47 language tag used by the recognizer and voice picker.
        rate: Speech rate in words per minute (175 is neutral).
        engine: ``auto``, ``edge`` or ``pyttsx3``.
        name: Optional explicit neural voice id (edge-tts).
        volume: Playback volume in ``[0, 1]``.
    """

    def __init__(
        self,
        *,
        language: str = "es-ES",
        rate: int = 175,
        listen_timeout: float = 6.0,
        phrase_time_limit: float = 12.0,
        engine: str = "auto",
        name: str = "",
        volume: float = 1.0,
    ) -> None:
        self._language = language
        self._rate = rate
        self._listen_timeout = listen_timeout
        self._phrase_time_limit = phrase_time_limit
        self._engine_pref = engine.strip().lower() or "auto"
        self._voice_name = name.strip()
        self._volume = max(0.0, min(1.0, float(volume)))
        self._recognizer: Any = None
        self._tts_engine: Any = None
        self._tts_lock = threading.RLock()
        if sr is not None:
            recognizer = sr.Recognizer()
            recognizer.energy_threshold = 300
            recognizer.dynamic_energy_threshold = True
            recognizer.pause_threshold = 0.8
            self._recognizer = recognizer

    # ---------------------------------------------------------------- features
    @property
    def can_speak(self) -> bool:
        """Whether any text-to-speech backend is available."""
        if pyttsx3 is not None:
            return True
        return self._edge_available()

    @property
    def can_listen(self) -> bool:
        """Whether a speech recognition backend is installed."""
        return sr is not None

    @property
    def engine(self) -> str:
        """The engine that will actually be used right now."""
        if self._engine_pref == "pyttsx3" and pyttsx3 is not None:
            return "pyttsx3"
        if self._engine_pref in {"auto", "edge"} and self._edge_available():
            return "edge"
        if pyttsx3 is not None:
            return "pyttsx3"
        return "none"

    def _edge_available(self) -> bool:
        return _module_available("edge_tts") and _module_available("pygame")

    # ------------------------------------------------------------------- input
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

    # ------------------------------------------------------------------ output
    def speak(self, text: str) -> bool:
        """Speak ``text`` with the best available engine."""
        prepared = prepare_speech(text)
        if not prepared:
            return False
        with self._tts_lock:
            if self._engine_pref in {"auto", "edge"} and self._edge_available():
                if self._speak_edge(prepared):
                    return True
                logger.info("Neural voice failed, falling back to the local engine")
            return self._speak_local(prepared)

    def _speak_edge(self, text: str) -> bool:
        try:
            import edge_tts
            import pygame
        except ImportError:
            return False

        voice = self._voice_name or voice_for_language(self._language)
        percent = int(max(-40, min(40, round((self._rate - 175) / 175 * 100))))
        rate = f"{percent:+d}%"
        audio_path = Path(tempfile.mktemp(suffix=".mp3"))
        mixer_ready = False
        try:
            communicate = edge_tts.Communicate(text, voice, rate=rate)
            asyncio.run(communicate.save(str(audio_path)))
            pygame.mixer.init()
            mixer_ready = True
            pygame.mixer.music.load(str(audio_path))
            pygame.mixer.music.set_volume(self._volume)
            pygame.mixer.music.play()
            clock = pygame.time.Clock()
            while pygame.mixer.music.get_busy():
                clock.tick(20)
            return True
        except Exception:
            logger.warning("Neural speech synthesis failed", exc_info=True)
            return False
        finally:
            if mixer_ready:
                try:
                    pygame.mixer.music.stop()
                    pygame.mixer.music.unload()
                    pygame.mixer.quit()
                except Exception:
                    logger.debug("Could not release the audio mixer", exc_info=True)
            try:
                audio_path.unlink(missing_ok=True)
            except OSError:
                logger.debug("Could not delete the temporary audio file", exc_info=True)

    def _speak_local(self, text: str) -> bool:
        if pyttsx3 is None:
            logger.warning("Speech synthesis is not installed")
            return False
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
        with_volume = getattr(engine, "setProperty", None)
        if callable(with_volume):
            try:
                engine.setProperty("volume", self._volume)
            except Exception:
                logger.debug("The local engine does not support volume", exc_info=True)
        self._select_voice(engine)
        self._tts_engine = engine
        return engine

    def _select_voice(self, engine: Any) -> None:
        try:
            voices = engine.getProperty("voices") or []
        except Exception:
            logger.warning("Could not enumerate text-to-speech voices")
            return
        if self._voice_name:
            for voice in voices:
                if self._voice_name.casefold() in str(getattr(voice, "id", "")).casefold():
                    engine.setProperty("voice", voice.id)
                    return
        language_prefix = self._language.split("-")[0].lower()
        for voice in voices:
            voice_id = str(getattr(voice, "id", ""))
            languages = [str(item).lower() for item in (getattr(voice, "languages", None) or [])]
            if language_prefix in voice_id.lower() or any(language_prefix in item for item in languages):
                engine.setProperty("voice", voice_id)
                return
