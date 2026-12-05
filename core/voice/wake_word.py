"""Wake word detection using Picovoice Porcupine (offline, cross-platform)."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable, Optional

import pvporcupine
import pyaudio

logger = logging.getLogger(__name__)


class PorcupineWakeWord:
    """Low-level Porcupine wake word engine wrapper.

    Args:
        keyword_paths: Paths to .ppn keyword files
        sensitivities: Per-keyword sensitivity (0-1)
        access_key: Picovoice access key (get free at console.picovoice.ai)
    """

    def __init__(
        self,
        *,
        keyword_paths: list[str],
        sensitivities: Optional[list[float]] = None,
        access_key: str,
    ) -> None:
        if not access_key:
            raise ValueError("Porcupine access_key is required. Get one free at console.picovoice.ai")

        self._keyword_paths = keyword_paths
        self._sensitivities = sensitivities or [0.5] * len(keyword_paths)
        self._access_key = access_key

        self._handle = pvporcupine.create(
            access_key=self._access_key,
            keyword_paths=self._keyword_paths,
            sensitivities=self._sensitivities,
        )
        self.sample_rate = self._handle.sample_rate
        self.frame_length = self._handle.frame_length

        logger.info(
            "Porcupine initialized: %d keywords, sample_rate=%d, frame_length=%d",
            len(keyword_paths),
            self.sample_rate,
            self.frame_length,
        )

    def process(self, pcm: bytes) -> bool:
        """Process audio frame, return True if wake word detected."""
        expected_len = self.frame_length * 2  # 16-bit = 2 bytes
        if len(pcm) != expected_len:
            raise ValueError(
                f"Expected {expected_len} bytes, got {len(pcm)}"
            )
        result = self._handle.process(pcm)
        return result >= 0  # Returns keyword index or -1

    def delete(self) -> None:
        """Release Porcupine resources."""
        if self._handle is not None:
            self._handle.delete()
            self._handle = None

    def __enter__(self) -> "PorcupineWakeWord":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.delete()


class WakeWordDetector:
    """High-level wake word detector with audio streaming.

    Usage:
        detector = WakeWordDetector(
            keyword_paths=["hey_jarvis.ppn"],
            access_key="your_picovoice_key",
            on_detected=lambda: print("Wake word!")
        )
        detector.start()  # Non-blocking, runs in background thread
    """

    def __init__(
        self,
        *,
        keyword_paths: list[str],
        sensitivities: Optional[list[float]] = None,
        access_key: str,
        on_detected: Optional[Callable[[], None]] = None,
        input_device_index: Optional[int] = None,
    ) -> None:
        if not access_key:
            raise ValueError("Porcupine access_key is required. Get one free at console.picovoice.ai")

        self._keyword_paths = keyword_paths
        self._sensitivities = sensitivities
        self._access_key = access_key
        self._on_detected = on_detected
        self._input_device_index = input_device_index

        self._porcupine: Optional[PorcupineWakeWord] = None
        self._audio: Optional[pyaudio.PyAudio] = None
        self._stream: Optional[pyaudio.Stream] = None
        self._running = False
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Start listening for wake word (non-blocking)."""
        if self._running:
            logger.warning("Wake word detector already running")
            return

        # Allow dependency injection for testing
        if self._porcupine is None:
            self._porcupine = PorcupineWakeWord(
                keyword_paths=self._keyword_paths,
                sensitivities=self._sensitivities,
                access_key=self._access_key,
            )
        if self._audio is None:
            self._audio = pyaudio.PyAudio()
        if self._stream is None:
            self._stream = self._audio.open(
                rate=self._porcupine.sample_rate,
                channels=1,
                format=pyaudio.paInt16,
                input=True,
                frames_per_buffer=self._porcupine.frame_length,
                input_device_index=self._input_device_index,
            )

        self._running = True
        self._thread = threading.Thread(target=self._listen_loop, daemon=True)
        self._thread.start()
        logger.info("Wake word detector started")

    def stop(self) -> None:
        """Stop listening."""
        if not self._running:
            return

        self._running = False
        if self._thread:
            self._thread.join(timeout=2.0)
        if self._stream:
            self._stream.stop_stream()
            self._stream.close()
        if self._audio:
            self._audio.terminate()
        if self._porcupine:
            self._porcupine.delete()
        logger.info("Wake word detector stopped")

    def _listen_loop(self) -> None:
        """Main audio processing loop."""
        while self._running:
            try:
                pcm = self._stream.read(
                    self._porcupine.frame_length, exception_on_overflow=False
                )
                self._process_frame(pcm)
            except Exception as e:
                logger.error("Wake word loop error: %s", e)
                break

    def _process_frame(self, pcm: bytes) -> None:
        """Process a single audio frame."""
        result = self._porcupine.process(pcm)
        # Ensure boolean comparison works with mocks
        if result is True or (isinstance(result, int) and result >= 0):
            logger.info("Wake word detected!")
            if self._on_detected:
                self._on_detected()

    def __enter__(self) -> "WakeWordDetector":
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.stop()


def create_builtin_keyword(keyword: str = "hey_jarvis") -> Path:
    """Create a built-in keyword file path.

    Note: For production, download .ppn files from Picovoice Console
    for your platform. This creates a placeholder for testing.
    """
    keywords_dir = Path(__file__).parent / "keywords"
    keywords_dir.mkdir(exist_ok=True)
    keyword_path = keywords_dir / f"{keyword}.ppn"

    if not keyword_path.exists():
        # Create minimal valid Porcupine keyword file structure for testing
        # Real .ppn files are binary models from Picovoice Console
        keyword_path.write_bytes(b"PV_KEYWORD_PLACEHOLDER")

    return keyword_path