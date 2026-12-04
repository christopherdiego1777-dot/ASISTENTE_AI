"""Cross-platform application launcher and window control plugin."""

from __future__ import annotations

import logging
import platform
import re
import shlex
import shutil
import subprocess
import webbrowser
from collections.abc import Sequence
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlparse

from plugins.base_plugin import BasePlugin, PluginResult, normalize_text

logger = logging.getLogger(__name__)

_COMMAND_PREFIX = re.compile(r"^(?:open|abrir|launch|run|ejecutar|start)\s+", re.IGNORECASE)
_ACTION_PREFIX = re.compile(
    r"^(?:open|abrir|launch|run|ejecutar|start|close|cerrar|minimize|minimizar)\b",
    re.IGNORECASE,
)
_URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)
_UNSAFE_CHARACTERS = re.compile(r"[;&|<>$`\r\n]")
_BARE_VERBS = frozenset({"open", "abrir", "launch", "run", "ejecutar", "start"})
_APP_ALIASES: dict[str, str] = {
    "calc": "calculator",
    "calculator": "calculator",
    "calculadora": "calculator",
    "notepad": "editor",
    "notes": "editor",
    "editor": "editor",
    "bloc de notas": "editor",
    "files": "files",
    "archivos": "files",
    "explorer": "files",
    "explorador": "files",
    "terminal": "terminal",
    "consola": "terminal",
}
_ALLOWED_EXECUTABLES = frozenset(
    {
        "calc",
        "calc.exe",
        "notepad",
        "notepad.exe",
        "explorer",
        "explorer.exe",
        "code",
        "code.cmd",
        "gedit",
        "kate",
        "gnome-calculator",
        "kcalc",
        "xdg-open",
    }
)
_WINDOW_ACTIONS: tuple[tuple[re.Pattern[str], tuple[str, ...], str], ...] = (
    (
        re.compile(r"\b(?:minimize all|minimizar todo)\b"),
        ("win", "d"),
        "Minimized all windows.",
    ),
    (
        re.compile(r"\b(?:switch window|cambiar ventana|next window)\b"),
        ("alt", "tab"),
        "Switched to the next window.",
    ),
    (
        re.compile(r"\b(?:close window|cerrar ventana)\b"),
        ("alt", "f4"),
        "Sent the close shortcut to the active window.",
    ),
)


class AppLauncherPlugin(BasePlugin):
    """Open local applications, URLs, allowlisted commands and window actions."""

    name: ClassVar[str] = "app_launcher"
    description: ClassVar[str] = "Opens applications, URLs and allowlisted system commands."
    triggers: ClassVar[tuple[str, ...]] = (
        "open",
        "abrir",
        "launch",
        "run",
        "ejecutar",
        "start",
        "close",
        "cerrar",
        "minimize",
        "minimizar",
        "window",
        "ventana",
        "calculator",
        "calculadora",
        "notepad",
        "terminal",
        "files",
        "archivos",
    )
    priority: ClassVar[int] = 50

    def match_score(self, query: str) -> int:
        """Prefer explicit launch verbs and known application aliases."""
        normalized = normalize_text(query)
        if normalized in _BARE_VERBS:
            return 150
        if _ACTION_PREFIX.match(normalized):
            return 200
        alias = self._find_alias(normalized)
        return len(alias) if alias else 0

    def execute(self, query: str) -> PluginResult:
        """Interpret the command and launch the requested target."""
        normalized = normalize_text(query)
        window_result = self._handle_window_action(normalized)
        if window_result is not None:
            return window_result

        target = self._extract_target(query)
        if not target:
            return PluginResult(
                self.name,
                False,
                "Provide an application, URL or allowlisted command, for example: open calculator.",
            )
        if self._is_url(target):
            return self._open_url(target)
        alias = self._find_alias(normalize_text(target))
        if alias is not None:
            return self._launch_application(alias)
        return self._run_command(target)

    @staticmethod
    def _extract_target(query: str) -> str:
        stripped = query.strip()
        if _COMMAND_PREFIX.match(stripped):
            stripped = _COMMAND_PREFIX.sub("", stripped, count=1)
        return stripped.strip().strip("\"'")

    @staticmethod
    def _find_alias(normalized: str) -> str | None:
        if normalized in _APP_ALIASES:
            return _APP_ALIASES[normalized]
        for alias, canonical in _APP_ALIASES.items():
            if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", normalized):
                return canonical
        return None

    @staticmethod
    def _is_url(target: str) -> bool:
        if not _URL_PATTERN.match(target):
            return False
        parsed = urlparse(target)
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)

    def _handle_window_action(self, normalized: str) -> PluginResult | None:
        for pattern, keys, message in _WINDOW_ACTIONS:
            if not pattern.search(normalized):
                continue
            try:
                import pyautogui
            except Exception:
                logger.exception("Window control requires PyAutoGUI and a desktop session")
                return PluginResult(self.name, False, "Window control is not available in this environment.")
            try:
                pyautogui.hotkey(*keys)
            except Exception:
                logger.exception("Window shortcut %s failed", keys)
                return PluginResult(self.name, False, "The window shortcut could not be sent.")
            logger.info("Sent window shortcut %s", "+".join(keys))
            return PluginResult(self.name, True, message)
        return None

    def _open_url(self, url: str) -> PluginResult:
        try:
            opened = webbrowser.open(url, new=2)
        except Exception:
            logger.exception("Could not open URL %s", url)
            return PluginResult(self.name, False, "The URL could not be opened.")
        if not opened:
            return PluginResult(self.name, False, "No default browser accepted the URL.")
        logger.info("Opened URL %s", url)
        return PluginResult(self.name, True, f"Opened {url} in the default browser.")

    def _launch_application(self, canonical_name: str) -> PluginResult:
        command = self._application_command(canonical_name)
        if command is None:
            return PluginResult(self.name, False, f"No available executable was found for '{canonical_name}'.")
        try:
            subprocess.Popen(
                command,
                cwd=Path.home(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except (OSError, ValueError):
            logger.exception("Could not launch %s with command %s", canonical_name, command)
            return PluginResult(self.name, False, f"'{canonical_name}' could not be launched.")
        logger.info("Launched %s with %s", canonical_name, command)
        return PluginResult(self.name, True, f"Launched {canonical_name}.")

    def _application_command(self, canonical_name: str) -> list[str] | None:
        system = platform.system()
        if canonical_name == "calculator":
            if system == "Windows":
                return ["calc.exe"]
            if system == "Darwin":
                return ["open", "-a", "Calculator"]
            executable = first_available(("gnome-calculator", "kcalc", "xcalc"))
            return [executable] if executable else None
        if canonical_name == "editor":
            if system == "Windows":
                return ["notepad.exe"]
            if system == "Darwin":
                return ["open", "-a", "TextEdit"]
            executable = first_available(("gedit", "kate", "mousepad", "xed"))
            return [executable] if executable else None
        if canonical_name == "files":
            if system == "Windows":
                return ["explorer.exe", str(Path.home())]
            if system == "Darwin":
                return ["open", str(Path.home())]
            executable = first_available(("xdg-open", "nautilus", "thunar"))
            return [executable, str(Path.home())] if executable else None
        if canonical_name == "terminal":
            if system == "Windows":
                executable = first_available(("wt.exe", "powershell.exe", "cmd.exe"))
                return [executable] if executable else None
            if system == "Darwin":
                return ["open", "-a", "Terminal"]
            executable = first_available(("gnome-terminal", "konsole", "xterm"))
            return [executable] if executable else None
        return None

    def _run_command(self, target: str) -> PluginResult:
        if _UNSAFE_CHARACTERS.search(target):
            return PluginResult(self.name, False, "The command contains disallowed shell characters.")
        try:
            parts = shlex.split(target)
        except ValueError:
            return PluginResult(self.name, False, "The command could not be parsed.")
        if not parts:
            return PluginResult(self.name, False, "The command is empty.")

        executable = Path(parts[0]).name.lower()
        if executable not in _ALLOWED_EXECUTABLES:
            allowed = ", ".join(sorted(_ALLOWED_EXECUTABLES))
            return PluginResult(
                self.name,
                False,
                f"Command '{executable}' is not allowlisted. Allowed executables: {allowed}.",
            )
        resolved = shutil.which(parts[0])
        if resolved is None:
            return PluginResult(self.name, False, f"Executable '{parts[0]}' was not found on PATH.")
        try:
            subprocess.Popen(
                [resolved, *parts[1:]],
                cwd=Path.home(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except (OSError, ValueError):
            logger.exception("Could not start allowlisted command %s", parts[0])
            return PluginResult(self.name, False, f"'{executable}' could not be started.")
        logger.info("Started allowlisted command %s", executable)
        return PluginResult(self.name, True, f"Started {executable}.")


def first_available(candidates: Sequence[str]) -> str | None:
    """Return the first executable found on PATH."""
    for candidate in candidates:
        if shutil.which(candidate):
            return candidate
    return None
