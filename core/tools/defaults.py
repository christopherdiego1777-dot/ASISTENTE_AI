"""Register the default tools the agent may use on the local machine."""

from __future__ import annotations

import fnmatch
import logging
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import psutil

from core.awareness.snapshot import collect_recent_files
from core.awareness.store import AwarenessStore
from core.self_extension import write_candidate
from core.tools.computer import ComputerController
from core.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

_SKIP_DIRECTORIES = frozenset(
    {".git", ".venv", ".pytest_cache", "__pycache__", "node_modules", "site-packages", "appdata"}
)


def build_default_registry(
    *,
    controller: ComputerController,
    awareness: AwarenessStore | None = None,
    tracker: Any = None,
    project_root: Path | None = None,
    enable_control: bool = True,
) -> ToolRegistry:
    """Create a registry with the assistant's standard capabilities."""
    registry = ToolRegistry()

    def system_status() -> str:
        cpu = psutil.cpu_percent(interval=0.2)
        memory = psutil.virtual_memory()
        disk = psutil.disk_usage(Path.home().anchor or os.sep)
        return (
            f"CPU {cpu:.1f}% ({psutil.cpu_count(logical=True)} núcleos). "
            f"RAM {_gb(memory.used)}/{_gb(memory.total)} GB ({memory.percent:.0f}%). "
            f"Disco {_gb(disk.free)} GB libres de {_gb(disk.total)} GB."
        )

    def recent_files(days: int = 7, limit: int = 15) -> str:
        count = _as_int(limit, 15)
        window = _as_int(days, 7)
        snapshot = awareness.latest if awareness is not None else None
        if snapshot is not None and snapshot.recent_files:
            files = [
                item
                for item in snapshot.recent_files
                if item.modified >= time.time() - window * 86400
            ][:count]
            if files:
                return "\n".join(f"- {item.path}" for item in files)
        fresh = collect_recent_files(days=window, limit=count)
        if not fresh:
            return "No encontré archivos recientes en Escritorio, Documentos ni Descargas."
        return "\n".join(f"- {item.path}" for item in fresh)

    def current_activity() -> str:
        if tracker is None:
            return "El seguimiento de actividad está desactivado."
        return tracker.summary()

    def pc_changes() -> str:
        if awareness is None:
            return "El análisis del equipo está desactivado."
        changes = awareness.changes()
        if changes is None:
            return "Todavía no tengo un análisis del equipo."
        if changes.is_first_run:
            return "Es la primera sesión con análisis del equipo."
        if not changes.has_changes:
            return "No hay cambios importantes desde la última sesión."
        parts: list[str] = []
        if changes.new_software:
            parts.append("Software nuevo: " + ", ".join(changes.new_software))
        if changes.removed_software:
            parts.append("Software eliminado: " + ", ".join(changes.removed_software))
        if changes.new_files:
            parts.append(f"{len(changes.new_files)} archivo(s) nuevos")
        if changes.disk_free_delta:
            parts.append(f"Disco libre cambió {_gb(abs(changes.disk_free_delta))} GB")
        return "; ".join(parts)

    def installed_software(query: str = "", limit: int = 15) -> str:
        if awareness is None or awareness.latest is None:
            return "Todavía no tengo el inventario de software."
        wanted = str(query).strip().casefold()
        entries = [
            item for item in awareness.latest.software if not wanted or wanted in item.name.casefold()
        ]
        if not entries:
            return "No encontré software que coincida."
        return "\n".join(
            f"- {item.name}" + (f" {item.version}" if item.version else "")
            for item in entries[: _as_int(limit, 15)]
        )

    def search_files(pattern: str, root: str | None = None, limit: int = 20) -> str:
        needle = str(pattern).strip()
        if not needle:
            raise ValueError("pattern cannot be empty")
        base = Path(root).expanduser() if root else Path.home()
        if not base.is_dir():
            raise ValueError(f"the search root does not exist: {base}")
        matches: list[str] = []
        stack: list[tuple[Path, int]] = [(base, 0)]
        while stack and len(matches) < _as_int(limit, 20):
            current, depth = stack.pop()
            try:
                with os.scandir(current) as entries:
                    for entry in entries:
                        if entry.is_dir(follow_symlinks=False):
                            name = entry.name.casefold()
                            if depth < 4 and name not in _SKIP_DIRECTORIES and not name.startswith("."):
                                stack.append((Path(entry.path), depth + 1))
                        elif entry.is_file(follow_symlinks=False):
                            name = entry.name.casefold()
                            if fnmatch.fnmatch(name, needle.casefold()) or needle.casefold() in name:
                                matches.append(entry.path)
                                if len(matches) >= _as_int(limit, 20):
                                    break
            except OSError:
                continue
        if not matches:
            return "No encontré archivos que coincidan."
        return "\n".join(f"- {path}" for path in matches)

    def remember(text: str) -> str:
        if awareness is None:
            raise ValueError("memory is disabled")
        awareness.remember(text)
        return "Lo recordaré."

    def recall_notes() -> str:
        if awareness is None:
            return "La memoria está desactivada."
        notes = awareness.notes()
        if not notes:
            return "No tengo notas guardadas."
        return "\n".join(f"- {item['text']}" for item in notes)

    def open_url(url: str) -> str:
        parsed = urlparse(str(url).strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("only http and https URLs are supported")
        import webbrowser

        if not webbrowser.open(str(url), new=2):
            raise RuntimeError("the default browser rejected the URL")
        return f"Abrí {url}."

    def generate_plugin(name: str, code: str) -> str:
        target_dir = (project_root or Path.cwd()) / "data" / "generated_plugins"
        target = write_candidate(target_dir, str(name), str(code))
        return (
            f"Guardé un plugin candidato en {target}. No se ejecutará solo: "
            "revísalo y, si estás de acuerdo, muévelo a plugins/ para activarlo."
        )

    registry.register("system_status", "Estado actual de CPU, RAM y disco.", system_status)
    registry.register(
        "recent_files",
        "Lista archivos recientes. args: days (int), limit (int).",
        recent_files,
    )
    registry.register(
        "current_activity",
        "Describe las aplicaciones que el usuario usó recientemente.",
        current_activity,
    )
    registry.register("pc_changes", "Cambios detectados en el equipo desde la última sesión.", pc_changes)
    registry.register(
        "installed_software",
        "Busca software instalado. args: query (str), limit (int).",
        installed_software,
    )
    registry.register(
        "search_files",
        "Busca archivos por nombre. args: pattern (str), root (str), limit (int).",
        search_files,
    )
    registry.register("remember", "Guarda una nota persistente. args: text (str).", remember)
    registry.register("recall_notes", "Devuelve las notas guardadas del usuario.", recall_notes)
    registry.register("open_url", "Abre una URL http/https. args: url (str).", open_url)
    registry.register(
        "open_path",
        "Abre un archivo o carpeta existente. args: path (str).",
        controller.open_path,
    )
    registry.register(
        "open_app",
        "Abre una aplicación instalada por nombre. args: name (str).",
        controller.open_app,
    )
    if enable_control:
        registry.register(
            "move_mouse",
            "Mueve el cursor. args: x (int), y (int), duration (float).",
            controller.move_mouse,
            dangerous=True,
        )
        registry.register(
            "click",
            "Hace clic con el mouse. args: x, y, button, clicks.",
            controller.click,
            dangerous=True,
        )
        registry.register("scroll", "Desplaza la rueda. args: amount (int).", controller.scroll)
        registry.register(
            "type_text",
            "Escribe texto en la ventana activa. args: text (str).",
            controller.type_text,
            dangerous=True,
        )
        registry.register(
            "press_keys",
            "Pulsa teclas o atajos. args: keys (str). Ej: 'ctrl+s'.",
            controller.press_keys,
        )
        registry.register(
            "screenshot", "Toma una captura de pantalla. args: path (str).", controller.screenshot
        )
    registry.register(
        "generate_plugin",
        "Crea un plugin candidato sin ejecutarlo. args: name (str), code (str).",
        generate_plugin,
        dangerous=True,
    )
    return registry


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _gb(value: float) -> float:
    return round(value / (1024**3), 1)
