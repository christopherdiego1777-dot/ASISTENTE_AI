"""Real mouse, keyboard, app and screenshot control with a testable backend."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_UNSAFE = re.compile(r"[;&|<>$`\r\n]")
_KEY_PATTERN = re.compile(r"^[a-z0-9_+\-]+$")
_MAX_TEXT = 2000


class ComputerController:
    """High-level PC actions on top of an injectable pyautogui-like backend."""

    def __init__(self, backend: Any = None, *, screenshot_dir: Path | None = None) -> None:
        self._backend = backend
        self._screenshot_dir = screenshot_dir
        self._resolved = backend is not None

    # ----------------------------------------------------------------- backend
    def _api(self) -> Any:
        if not self._resolved:
            import pyautogui

            pyautogui.FAILSAFE = True
            pyautogui.PAUSE = 0.05
            self._backend = pyautogui
            self._resolved = True
        return self._backend

    @property
    def available(self) -> bool:
        if self._resolved:
            return self._backend is not None
        try:
            import pyautogui  # noqa: F401
        except Exception:
            return False
        return True

    def screen_size(self) -> tuple[int, int]:
        width, height = self._api().size()
        return int(width), int(height)

    def _clamp(self, x: int, y: int) -> tuple[int, int]:
        width, height = self.screen_size()
        return max(0, min(width - 1, int(x))), max(0, min(height - 1, int(y)))

    # ------------------------------------------------------------------- mouse
    def move_mouse(self, x: int, y: int, duration: float = 0.25) -> str:
        target_x, target_y = self._clamp(x, y)
        self._api().moveTo(target_x, target_y, duration=max(0.0, min(2.0, float(duration))))
        return f"Moví el cursor a ({target_x}, {target_y})."

    def click(
        self,
        x: int | None = None,
        y: int | None = None,
        button: str = "left",
        clicks: int = 1,
    ) -> str:
        if button not in {"left", "right", "middle"}:
            raise ValueError("button must be left, right or middle")
        clicks = max(1, min(3, int(clicks)))
        api = self._api()
        if x is not None and y is not None:
            api.moveTo(*self._clamp(x, y), duration=0.15)
            api.click(button=button, clicks=clicks, interval=0.12)
        else:
            api.click(button=button, clicks=clicks, interval=0.12)
        where = "" if x is None or y is None else f" en ({int(x)}, {int(y)})"
        return f"Hice {clicks} clic(s) {button}{where}."

    def scroll(self, amount: int) -> str:
        amount = max(-30, min(30, int(amount)))
        if amount == 0:
            return "No desplazé nada."
        self._api().scroll(amount)
        direction = "arriba" if amount > 0 else "abajo"
        return f"Desplacé {abs(amount)} pasos hacia {direction}."

    # ---------------------------------------------------------------- keyboard
    def type_text(self, text: str, interval: float = 0.02) -> str:
        cleaned = str(text)
        if not cleaned:
            raise ValueError("text cannot be empty")
        if len(cleaned) > _MAX_TEXT:
            raise ValueError(f"text is limited to {_MAX_TEXT} characters")
        api = self._api()
        lines = cleaned.split("\n")
        for index, line in enumerate(lines):
            if line:
                api.write(line, interval=max(0.0, min(0.2, float(interval))))
            if index < len(lines) - 1:
                api.press("enter")
        return f"Escribí {len(cleaned)} caracteres."

    def press_keys(self, keys: str | list[str]) -> str:
        if isinstance(keys, str):
            parts = [part.strip().lower() for part in keys.replace(" ", "+").split("+") if part.strip()]
        else:
            parts = [str(part).strip().lower() for part in keys if str(part).strip()]
        if not parts:
            raise ValueError("no keys were provided")
        for part in parts:
            if not _KEY_PATTERN.match(part):
                raise ValueError(f"unsupported key: {part}")
        api = self._api()
        if len(parts) == 1:
            api.press(parts[0])
        else:
            api.hotkey(*parts)
        return "Pulsé " + "+".join(parts) + "."

    # ------------------------------------------------------------------ system
    def screenshot(self, path: str | None = None) -> str:
        target = Path(path).expanduser() if path else self._default_screenshot_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        self._api().screenshot(str(target))
        return f"Guardé una captura en {target}."

    def _default_screenshot_path(self) -> Path:
        base = self._screenshot_dir or (Path.home() / "Pictures" / "AsistenteAI")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        return base / f"captura-{stamp}.png"

    def open_path(self, path: str) -> str:
        target = Path(path).expanduser()
        if not target.exists():
            raise ValueError(f"the path does not exist: {target}")
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return f"Abrí {target}."

    def open_app(self, name: str) -> str:
        cleaned = str(name).strip().strip("\"'")
        if not cleaned:
            raise ValueError("application name cannot be empty")
        if _UNSAFE.search(cleaned):
            raise ValueError("application name contains unsafe characters")
        resolved = shutil.which(cleaned)
        if resolved:
            subprocess.Popen(
                [resolved],
                cwd=Path.home(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return f"Abrí {Path(cleaned).name}."
        if sys.platform == "win32":
            try:
                os.startfile(cleaned)  # type: ignore[attr-defined]
            except OSError as exc:
                raise ValueError(f"I could not find the application '{cleaned}'") from exc
            return f"Intenté abrir {cleaned}."
        raise ValueError(f"I could not find the application '{cleaned}'")
