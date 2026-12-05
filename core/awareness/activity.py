"""Low-cost foreground activity sampling ("the assistant is watching")."""

from __future__ import annotations

import logging
import sys
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ActivitySample:
    """One observation of the window the user is working in."""

    at: str
    app: str
    title: str


def sample_foreground() -> ActivitySample:
    """Return the current foreground window, or an empty sample on failure."""
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if sys.platform != "win32":  # pragma: no cover - Windows is the target
        return ActivitySample(at=stamp, app="", title="")
    try:
        import ctypes

        import psutil

        user32 = ctypes.windll.user32
        handle = user32.GetForegroundWindow()
        if not handle:
            return ActivitySample(at=stamp, app="", title="")
        length = int(user32.GetWindowTextLengthW(handle))
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, buffer, length + 1)
        process_id = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(process_id))
        app = ""
        if process_id.value:
            try:
                app = psutil.Process(int(process_id.value)).name()
            except (psutil.Error, OSError):
                app = ""
        return ActivitySample(at=stamp, app=app, title=buffer.value.strip())
    except Exception:  # pragma: no cover - defensive, never break the app
        logger.debug("Foreground window sampling failed", exc_info=True)
        return ActivitySample(at=stamp, app="", title="")


class ActivityTracker:
    """Sample the foreground window on a background thread and keep a ring."""

    def __init__(
        self,
        sampler: Callable[[], ActivitySample] | None = None,
        *,
        interval: float = 20.0,
        max_entries: int = 240,
    ) -> None:
        self._sampler = sampler or sample_foreground
        self._interval = max(1.0, float(interval))
        self._samples: deque[ActivitySample] = deque(maxlen=max_entries)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def sample_now(self) -> ActivitySample:
        """Take one sample synchronously and store it."""
        try:
            sample = self._sampler()
        except Exception:  # pragma: no cover - defensive
            logger.debug("Activity sampler raised", exc_info=True)
            sample = ActivitySample(at=_now(), app="", title="")
        with self._lock:
            self._samples.append(sample)
        return sample

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self.sample_now()
        self._thread = threading.Thread(target=self._loop, name="activity-tracker", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            self.sample_now()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def recent(self, limit: int = 10) -> list[ActivitySample]:
        with self._lock:
            return list(self._samples)[-limit:]

    def current(self) -> ActivitySample | None:
        with self._lock:
            return self._samples[-1] if self._samples else None

    def summary(self, *, top: int = 3) -> str:
        """Human-readable description of what the user has been doing."""
        with self._lock:
            samples = list(self._samples)
        if not samples:
            return "Sin actividad registrada todavía."

        counts: dict[str, int] = {}
        for sample in samples:
            label = sample.app or _app_from_title(sample.title)
            if label:
                counts[label] = counts.get(label, 0) + 1
        ranked = sorted(counts.items(), key=lambda item: item[1], reverse=True)[:top]
        current = samples[-1]
        parts = [f"{name} ({count} muestras)" for name, count in ranked]
        lead = ", ".join(parts) if parts else "actividad no identificada"
        latest = current.title or current.app
        if latest:
            return f"Últimas aplicaciones: {lead}. Ventana actual: {latest[:120]}."
        return f"Últimas aplicaciones: {lead}."


def _app_from_title(title: str) -> str:
    return title.split(" - ")[0].strip() if title else ""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
