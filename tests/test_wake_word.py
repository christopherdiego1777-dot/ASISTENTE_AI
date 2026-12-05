"""Unit tests for wake word detection."""

from __future__ import annotations

from unittest.mock import MagicMock, Mock, patch

import pytest


class TestPorcupineWakeWord:
    """Tests for Porcupine wake word engine."""

    @patch("core.voice.wake_word.pvporcupine")
    def test_initialization(self, mock_pvporcupine: MagicMock) -> None:
        """Detector initializes with keyword."""
        mock_handle = MagicMock()
        mock_handle.sample_rate = 16000
        mock_handle.frame_length = 512
        mock_pvporcupine.create.return_value = mock_handle

        from core.voice.wake_word import PorcupineWakeWord
        detector = PorcupineWakeWord(keyword_paths=["dummy.ppn"], access_key="test_key")

        assert detector.sample_rate == 16000
        assert detector.frame_length == 512
        mock_pvporcupine.create.assert_called_once_with(
            access_key="test_key",
            keyword_paths=["dummy.ppn"],
            sensitivities=[0.5],
        )

    @patch("core.voice.wake_word.pvporcupine")
    def test_process_returns_false_for_silence(self, mock_pvporcupine: MagicMock) -> None:
        """Silence should not trigger wake word."""
        mock_handle = MagicMock()
        mock_handle.sample_rate = 16000
        mock_handle.frame_length = 512
        mock_handle.process.return_value = -1
        mock_pvporcupine.create.return_value = mock_handle

        from core.voice.wake_word import PorcupineWakeWord
        detector = PorcupineWakeWord(keyword_paths=["dummy.ppn"], access_key="test_key")

        silence = bytes(1024)
        result = detector.process(silence)
        assert result is False

    @patch("core.voice.wake_word.pvporcupine")
    def test_process_returns_true_on_detection(self, mock_pvporcupine: MagicMock) -> None:
        """Wake word detection returns True."""
        mock_handle = MagicMock()
        mock_handle.sample_rate = 16000
        mock_handle.frame_length = 512
        mock_handle.process.return_value = 0
        mock_pvporcupine.create.return_value = mock_handle

        from core.voice.wake_word import PorcupineWakeWord
        detector = PorcupineWakeWord(keyword_paths=["dummy.ppn"], access_key="test_key")

        silence = bytes(1024)
        result = detector.process(silence)
        assert result is True

    @patch("core.voice.wake_word.pvporcupine")
    def test_context_manager(self, mock_pvporcupine: MagicMock) -> None:
        """Detector works as context manager."""
        mock_handle = MagicMock()
        mock_handle.sample_rate = 16000
        mock_handle.frame_length = 512
        mock_pvporcupine.create.return_value = mock_handle

        from core.voice.wake_word import PorcupineWakeWord
        with PorcupineWakeWord(keyword_paths=["dummy.ppn"], access_key="test_key") as detector:
            assert detector.sample_rate == 16000
        mock_handle.delete.assert_called_once()


class TestWakeWordDetector:
    """Tests for high-level wake word detector logic."""

    def test_callback_on_detection(self) -> None:
        """Callback fires when wake word detected."""
        mock_porcupine = MagicMock()
        mock_porcupine.process.return_value = 0  # Detection!

        from core.voice.wake_word import WakeWordDetector
        callback = Mock()
        detector = WakeWordDetector(
            keyword_paths=["dummy.ppn"],
            access_key="test_key",
            on_detected=callback,
        )
        detector._porcupine = mock_porcupine

        detector._process_frame(bytes(1024))

        callback.assert_called_once()

    def test_no_callback_on_silence(self) -> None:
        """No callback when no wake word detected."""
        mock_porcupine = MagicMock()
        mock_porcupine.process.return_value = -1  # No detection

        from core.voice.wake_word import WakeWordDetector
        callback = Mock()
        detector = WakeWordDetector(
            keyword_paths=["dummy.ppn"],
            access_key="test_key",
            on_detected=callback,
        )
        detector._porcupine = mock_porcupine

        detector._process_frame(bytes(1024))

        callback.assert_not_called()

    def test_running_state(self) -> None:
        """Running state is managed correctly."""
        from core.voice.wake_word import WakeWordDetector
        detector = WakeWordDetector(
            keyword_paths=["dummy.ppn"],
            access_key="test_key",
        )
        assert detector._running is False

    def test_process_frame_validates_length(self) -> None:
        """Process frame validates input length via porcupine."""
        mock_porcupine = MagicMock()
        mock_porcupine.process.side_effect = ValueError("Invalid frame length")

        from core.voice.wake_word import WakeWordDetector
        detector = WakeWordDetector(
            keyword_paths=["dummy.ppn"],
            access_key="test_key",
        )
        detector._porcupine = mock_porcupine

        with pytest.raises(ValueError):
            detector._process_frame(bytes(100))

    def test_start_stop_idempotent(self) -> None:
        """Multiple start/stop calls are safe."""
        from core.voice.wake_word import WakeWordDetector
        detector = WakeWordDetector(
            keyword_paths=["dummy.ppn"],
            access_key="test_key",
        )

        # Should not raise
        detector.stop()
        detector.stop()

    @patch("core.voice.wake_word.pyaudio.PyAudio")
    @patch("core.voice.wake_word.pvporcupine")
    def test_start_creates_audio_stream(self, mock_pvporcupine: MagicMock, mock_pyaudio: MagicMock) -> None:
        """Start creates PyAudio stream with correct params."""
        mock_handle = MagicMock()
        mock_handle.sample_rate = 16000
        mock_handle.frame_length = 512
        mock_pvporcupine.create.return_value = mock_handle

        mock_audio = MagicMock()
        mock_stream = MagicMock()
        mock_pyaudio.return_value = mock_audio
        mock_audio.open.return_value = mock_stream
        mock_audio.paInt16 = 8

        from core.voice.wake_word import WakeWordDetector
        detector = WakeWordDetector(
            keyword_paths=["dummy.ppn"],
            access_key="test_key",
        )
        detector.start()

        mock_audio.open.assert_called_once()
        call_kwargs = mock_audio.open.call_args.kwargs
        assert call_kwargs["rate"] == 16000
        assert call_kwargs["channels"] == 1
        assert call_kwargs["format"] == 8

        detector.stop()

    @patch("core.voice.wake_word.pyaudio.PyAudio")
    @patch("core.voice.wake_word.pvporcupine")
    def test_stop_cleans_up_resources(self, mock_pvporcupine: MagicMock, mock_pyaudio: MagicMock) -> None:
        """Stop properly cleans up audio resources."""
        mock_handle = MagicMock()
        mock_handle.sample_rate = 16000
        mock_handle.frame_length = 512
        mock_pvporcupine.create.return_value = mock_handle

        mock_audio = MagicMock()
        mock_stream = MagicMock()
        mock_pyaudio.return_value = mock_audio
        mock_audio.open.return_value = mock_stream
        mock_audio.paInt16 = 8

        from core.voice.wake_word import WakeWordDetector
        detector = WakeWordDetector(
            keyword_paths=["dummy.ppn"],
            access_key="test_key",
        )
        detector.start()
        detector.stop()

        mock_stream.stop_stream.assert_called_once()
        mock_stream.close.assert_called_once()
        mock_audio.terminate.assert_called_once()
        mock_handle.delete.assert_called_once()