"""Turn snapshots and history into a short, human briefing for the user."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .snapshot import ChangeSet, Snapshot


@dataclass(frozen=True, slots=True)
class Briefing:
    """The greeting the assistant offers when a session starts."""

    greeting: str
    changes: tuple[str, ...] = ()
    suggestions: tuple[str, ...] = ()
    reminders: tuple[str, ...] = ()

    def lines(
        self,
        *,
        max_changes: int = 2,
        max_suggestions: int = 1,
        max_reminders: int = 1,
    ) -> list[str]:
        output: list[str] = [self.greeting]
        output.extend(self.changes[:max_changes])
        output.extend(self.suggestions[:max_suggestions])
        output.extend(self.reminders[:max_reminders])
        return [line for line in output if line]

    def as_text(self, **kwargs: int) -> str:
        return "\n".join(self.lines(**kwargs))


def build_briefing(
    *,
    assistant_name: str,
    first_run: bool,
    changes: ChangeSet | None,
    latest: Snapshot | None,
    last_session: dict[str, Any] | None = None,
    recent_tasks: list[dict[str, Any]] | None = None,
    activity_summary: str = "",
    now: datetime | None = None,
) -> Briefing:
    """Compose a concise greeting with changes, a suggestion and a reminder."""
    moment = now or datetime.now()
    user = (latest.username if latest else "") or ""
    greeting = f"{_salutation(moment.hour)}, {user}. Soy {assistant_name}." if user else (
        f"{_salutation(moment.hour)}. Soy {assistant_name}."
    )

    change_lines = _change_lines(first_run, changes, latest)
    suggestions = _suggestions(first_run, changes, latest, activity_summary)
    reminders = _reminders(last_session, recent_tasks)

    return Briefing(
        greeting=greeting,
        changes=tuple(change_lines),
        suggestions=tuple(suggestions),
        reminders=tuple(reminders),
    )


def _salutation(hour: int) -> str:
    if 5 <= hour < 12:
        return "Buenos días"
    if 12 <= hour < 20:
        return "Buenas tardes"
    return "Buenas noches"


def _change_lines(
    first_run: bool,
    changes: ChangeSet | None,
    latest: Snapshot | None,
) -> list[str]:
    if first_run:
        scope = ""
        if latest is not None:
            scope = f" ({latest.os_name}, {latest.cpu_count} núcleos, {_gb(latest.memory_total)} GB de RAM)"
        return [f"Primera vez: analicé tu equipo y guardé una línea base{scope}."]

    if changes is None:
        return ["Aún no tengo una foto reciente de tu equipo."]

    lines: list[str] = []
    if changes.new_software:
        lines.append("Nuevo software: " + ", ".join(changes.new_software[:3]) + ".")
    if changes.removed_software:
        lines.append("Desinstalaste: " + ", ".join(changes.removed_software[:3]) + ".")
    if changes.new_files:
        names = [_short(path) for path in changes.new_files[:3]]
        lines.append("Archivos nuevos: " + ", ".join(names) + ".")
    if changes.os_changed:
        lines.append("El sistema operativo cambió desde la última sesión.")
    if changes.memory_changed:
        lines.append("La memoria del equipo cambió.")
    if abs(changes.disk_free_delta) >= 512 * 1024 * 1024:
        amount = _gb(abs(changes.disk_free_delta))
        if changes.disk_free_delta > 0:
            lines.append(f"Liberaste {amount} GB de disco.")
        else:
            lines.append(f"Se ocuparon {amount} GB de disco.")
    if not lines:
        lines.append("No detecté cambios importantes desde la última sesión.")
    return lines


def _suggestions(
    first_run: bool,
    changes: ChangeSet | None,
    latest: Snapshot | None,
    activity_summary: str,
) -> list[str]:
    suggestions: list[str] = []
    if latest is not None and latest.disk_total:
        used_percent = (latest.disk_total - latest.disk_free) / latest.disk_total * 100.0
        if used_percent >= 90.0:
            suggestions.append(
                f"El disco está al {used_percent:.0f}%; puedo ayudarte a liberar espacio."
            )
    if changes is not None and changes.new_software:
        suggestions.append(f"¿Quieres que abra o configure {changes.new_software[0]}?")
    summary = activity_summary.strip()
    if summary and not summary.startswith("Sin actividad"):
        suggestions.append("Puedo retomar la aplicación donde la dejaste.")
    if first_run:
        suggestions.append("Puedo revisar tu PC, abrir apps, escribir o buscar archivos por ti.")
    if not suggestions:
        suggestions.append(
            "Dime qué necesitas: abrir apps, escribir, buscar archivos o controlar el mouse."
        )
    return suggestions


def _reminders(
    last_session: dict[str, Any] | None,
    recent_tasks: list[dict[str, Any]] | None,
) -> list[str]:
    reminders: list[str] = []
    tasks = recent_tasks or []
    if tasks:
        query = str(tasks[-1].get("query", "")).strip()
        if query:
            reminders.append(f"Recordatorio: la última vez trabajabas en «{_truncate(query, 70)}».")
    if last_session is not None:
        summary = str(last_session.get("summary", "")).strip()
        if summary:
            reminders.append("Sesión anterior: " + _truncate(summary, 80))
    if not reminders:
        reminders.append("Sin recordatorios pendientes.")
    return reminders


def _short(path: str) -> str:
    name = Path(path).name
    return name or path


def _truncate(text: str, limit: int) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "\u2026"


def _gb(value: int) -> float:
    return round(value / (1024**3), 1)
