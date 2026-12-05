"""Thread-safe persistence for snapshots, sessions, tasks and notes."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .snapshot import ChangeSet, Snapshot, diff_snapshots

logger = logging.getLogger(__name__)

_STATE_VERSION = 1


class AwarenessStore:
    """Persist what the assistant knows about the machine and its user.

    A single JSON file keeps the last two snapshots (so differences survive a
    restart), the session history, recent tasks and free-form notes. Writes are
    atomic to avoid corrupting the file if the process is interrupted.
    """

    def __init__(
        self,
        directory: Path,
        *,
        keep_sessions: int = 20,
        keep_tasks: int = 40,
        keep_notes: int = 100,
    ) -> None:
        self._directory = Path(directory)
        self._directory.mkdir(parents=True, exist_ok=True)
        self._path = self._directory / "awareness.json"
        self._keep_sessions = keep_sessions
        self._keep_tasks = keep_tasks
        self._keep_notes = keep_notes
        self._lock = threading.RLock()
        self._state = self._load()

    # ------------------------------------------------------------------ paths
    @property
    def path(self) -> Path:
        return self._path

    # ------------------------------------------------------------------ state
    def _load(self) -> dict[str, Any]:
        if not self._path.exists():
            return self._empty_state()
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.warning("Awareness state is unreadable, starting fresh", exc_info=True)
            return self._empty_state()
        if not isinstance(data, dict):
            return self._empty_state()
        data.setdefault("latest", None)
        data.setdefault("previous", None)
        data.setdefault("sessions", [])
        data.setdefault("tasks", [])
        data.setdefault("notes", [])
        data.setdefault("first_run_at", None)
        return data

    @staticmethod
    def _empty_state() -> dict[str, Any]:
        return {
            "version": _STATE_VERSION,
            "first_run_at": None,
            "latest": None,
            "previous": None,
            "sessions": [],
            "tasks": [],
            "notes": [],
        }

    def _save(self) -> None:
        payload = json.dumps(self._state, ensure_ascii=False, indent=2)
        try:
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=self._directory, delete=False, suffix=".tmp"
            ) as handle:
                handle.write(payload)
                temp_name = handle.name
            os.replace(temp_name, self._path)
        except OSError:
            logger.warning("Could not persist awareness state", exc_info=True)
            with contextlib.suppress(OSError, UnboundLocalError):
                os.unlink(temp_name)

    # --------------------------------------------------------------- snapshots
    @property
    def latest(self) -> Snapshot | None:
        with self._lock:
            data = self._state.get("latest")
        return Snapshot.from_dict(data) if data else None

    @property
    def previous(self) -> Snapshot | None:
        with self._lock:
            data = self._state.get("previous")
        return Snapshot.from_dict(data) if data else None

    @property
    def is_first_run(self) -> bool:
        with self._lock:
            return self._state.get("latest") is None

    def record_snapshot(self, snapshot: Snapshot) -> ChangeSet:
        """Store ``snapshot``, keeping the last one for future comparisons."""
        with self._lock:
            previous_data = self._state.get("latest")
            previous = Snapshot.from_dict(previous_data) if previous_data else None
            self._state["previous"] = previous_data
            self._state["latest"] = snapshot.to_dict()
            if not self._state.get("first_run_at"):
                self._state["first_run_at"] = snapshot.captured_at
            self._save()
        return diff_snapshots(previous, snapshot)

    def changes(self) -> ChangeSet | None:
        with self._lock:
            latest_data = self._state.get("latest")
            previous_data = self._state.get("previous")
        if not latest_data:
            return None
        latest = Snapshot.from_dict(latest_data)
        previous = Snapshot.from_dict(previous_data) if previous_data else None
        return diff_snapshots(previous, latest)

    # ---------------------------------------------------------------- sessions
    def begin_session(self, session_id: str, *, started_at: str | None = None) -> None:
        stamp = started_at or _now()
        with self._lock:
            self._state["sessions"].append(
                {"id": session_id, "started_at": stamp, "ended_at": None, "summary": ""}
            )
            self._state["sessions"] = self._state["sessions"][-self._keep_sessions :]
            if not self._state.get("first_run_at"):
                self._state["first_run_at"] = stamp
            self._save()

    def end_session(self, session_id: str, summary: str = "") -> None:
        with self._lock:
            for session in reversed(self._state["sessions"]):
                if session.get("id") == session_id:
                    session["ended_at"] = _now()
                    session["summary"] = summary.strip()
                    break
            self._save()

    def last_session(self) -> dict[str, Any] | None:
        with self._lock:
            for session in reversed(self._state["sessions"]):
                if session.get("ended_at"):
                    return dict(session)
        return None

    # ------------------------------------------------------------------- tasks
    def record_task(self, query: str, response: str, *, session_id: str | None = None) -> None:
        with self._lock:
            self._state["tasks"].append(
                {
                    "at": _now(),
                    "query": query.strip()[:500],
                    "response": response.strip()[:500],
                    "session_id": session_id or "",
                }
            )
            self._state["tasks"] = self._state["tasks"][-self._keep_tasks :]
            self._save()

    def recent_tasks(self, limit: int = 8) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._state["tasks"][-limit:]]

    # ------------------------------------------------------------------- notes
    def remember(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned:
            return
        with self._lock:
            self._state["notes"].append({"at": _now(), "text": cleaned[:500]})
            self._state["notes"] = self._state["notes"][-self._keep_notes :]
            self._save()

    def notes(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._state["notes"][-limit:]]

    # ---------------------------------------------------------------- context
    def context_summary(self, *, max_tasks: int = 5, max_notes: int = 5) -> str:
        """Compact, LLM-friendly description of the current awareness state."""
        with self._lock:
            latest_data = self._state.get("latest")
            previous_data = self._state.get("previous")
            tasks = [dict(item) for item in self._state["tasks"][-max_tasks:]]
            notes = [dict(item) for item in self._state["notes"][-max_notes:]]
        if not latest_data:
            return "Aún no he analizado este equipo."

        latest = Snapshot.from_dict(latest_data)
        previous = Snapshot.from_dict(previous_data) if previous_data else None
        changes = diff_snapshots(previous, latest)
        disk_used = latest.disk_total - latest.disk_free
        disk_percent = (disk_used / latest.disk_total * 100.0) if latest.disk_total else 0.0

        lines = [
            f"Equipo: {latest.hostname} ({latest.os_name} {latest.os_version}), "
            f"{latest.cpu_count} núcleos, {_gb(latest.memory_total)} GB de RAM.",
            f"Disco: {disk_percent:.1f}% usado, {_gb(latest.disk_free)} GB libres.",
            f"Aplicaciones detectadas: {len(latest.software)}.",
        ]
        if changes.is_first_run:
            lines.append("Es la primera sesión con análisis del equipo.")
        else:
            parts = []
            if changes.new_software:
                parts.append("software nuevo: " + ", ".join(changes.new_software[:4]))
            if changes.removed_software:
                parts.append("software eliminado: " + ", ".join(changes.removed_software[:4]))
            if changes.new_files:
                parts.append(f"{len(changes.new_files)} archivo(s) nuevos")
            lines.append("Cambios desde la última sesión: " + ("; ".join(parts) if parts else "ninguno."))
        if latest.top_processes:
            lines.append("Procesos pesados ahora: " + ", ".join(latest.top_processes[:5]) + ".")
        if tasks:
            lines.append(
                "Últimas peticiones: " + "; ".join(item.get("query", "")[:80] for item in tasks) + "."
            )
        if notes:
            lines.append("Notas del usuario: " + "; ".join(item.get("text", "")[:80] for item in notes) + ".")
        return "\n".join(lines)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _gb(value: int) -> float:
    return round(value / (1024**3), 1)
