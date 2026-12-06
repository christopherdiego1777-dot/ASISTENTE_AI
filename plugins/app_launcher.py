"""Cross-platform application launcher and window control plugin."""

from __future__ import annotations

import logging
import re
import webbrowser
from pathlib import Path
from typing import ClassVar
from urllib.parse import urlparse

from core.apps import existing_path, find_alias, open_application
from core.apps import open_path as open_existing_path
from plugins.base_plugin import BasePlugin, PluginResult, normalize_text

logger = logging.getLogger(__name__)

_COMMAND_PREFIX = re.compile(
    r"^(?:open|abre(?:me)?|abrir|launch|run|ejecutar|ejecuta|start|inicia(?:r)?|lanza(?:r)?|pon(?:me)?)\s+",
    re.IGNORECASE,
)
_ACTION_PREFIX = re.compile(
    r"^(?:open|abre(?:me)?|abrir|launch|run|ejecutar|ejecuta|start|inicia(?:r)?|lanza(?:r)?|pon(?:me)?"
    r"|close|cerrar|minimize|minimizar)\b",
    re.IGNORECASE,
)
_URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)
_BARE_VERBS = frozenset(
    {
        "open",
        "abre",
        "abreme",
        "abrir",
        "launch",
        "run",
        "ejecutar",
        "ejecuta",
        "start",
        "inicia",
        "lanza",
        "pon",
        "ponme",
    }
)
_WINDOW_ACTIONS: tuple[tuple[re.Pattern[str], tuple[str, ...], str], ...] = (
    (
        re.compile(r"\b(?:minimize all|minimizar todo)\b"),
        ("win", "d"),
        "Minimicé todas las ventanas.",
    ),
    (
        re.compile(r"\b(?:switch window|cambiar ventana|next window)\b"),
        ("alt", "tab"),
        "Cambié de ventana.",
    ),
    (
        re.compile(r"\b(?:close window|cerrar ventana)\b"),
        ("alt", "f4"),
        "Cerré la ventana activa.",
    ),
)


class AppLauncherPlugin(BasePlugin):
    """Open local applications, URLs, paths and window actions."""

    name: ClassVar[str] = "app_launcher"
    description: ClassVar[str] = "Opens applications, URLs, files and folders."
    triggers: ClassVar[tuple[str, ...]] = (
        "open",
        "abre",
        "abreme",
        "abrir",
        "launch",
        "run",
        "ejecutar",
        "ejecuta",
        "start",
        "inicia",
        "lanza",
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
        alias = find_alias(normalized)
        return len(alias) if alias else 0

    def execute(self, query: str) -> PluginResult:
        """Interpret the command and launch the requested target."""
        normalized = normalize_text(query)
        if normalized in _BARE_VERBS:
            return PluginResult(self.name, False, "¿Qué quieres que abra?")
        window_result = self._handle_window_action(normalized)
        if window_result is not None:
            return window_result

        target = self._extract_target(query)
        if not target:
            return PluginResult(self.name, False, "¿Qué quieres que abra?")

        if self._is_url(target):
            return self._open_url(target)

        path = existing_path(target)
        if path is not None:
            return self._open_path(path)

        try:
            message = open_application(target)
        except ValueError:
            logger.info("Application '%s' was not found", target)
            return PluginResult(self.name, False, f"No encontré «{target}».")

        return PluginResult(self.name, True, message)

    @staticmethod
    def _extract_target(query: str) -> str:
        stripped = query.strip()
        if _COMMAND_PREFIX.match(stripped):
            stripped = _COMMAND_PREFIX.sub("", stripped, count=1)
        return stripped.strip().strip("\"'")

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
                return PluginResult(self.name, False, "El control de ventanas no está disponible.")
            try:
                pyautogui.hotkey(*keys)
            except Exception:
                logger.exception("Window shortcut %s failed", keys)
                return PluginResult(self.name, False, "No pude enviar el atajo.")
            logger.info("Sent window shortcut %s", "+".join(keys))
            return PluginResult(self.name, True, message)
        return None

    def _open_url(self, url: str) -> PluginResult:
        try:
            opened = webbrowser.open(url, new=2)
        except Exception:
            logger.exception("Could not open URL %s", url)
            return PluginResult(self.name, False, "No pude abrir el enlace.")
        if not opened:
            return PluginResult(self.name, False, "Ningún navegador aceptó el enlace.")
        logger.info("Opened URL %s", url)
        return PluginResult(self.name, True, "Abrí el enlace en el navegador.")

    def _open_path(self, path: Path) -> PluginResult:
        try:
            message = open_existing_path(path)
        except (OSError, ValueError):
            logger.exception("Could not open path %s", path)
            return PluginResult(self.name, False, "No pude abrir ese archivo.")
        return PluginResult(self.name, True, message)
