"""System metrics plugin backed by psutil."""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import ClassVar

import psutil

from plugins.base_plugin import BasePlugin, PluginResult, normalize_text

logger = logging.getLogger(__name__)


class SystemMonitorPlugin(BasePlugin):
    """Report CPU, memory, disk and process information from the local host."""

    name: ClassVar[str] = "system_monitor"
    description: ClassVar[str] = "Reports CPU, memory, disk and process usage."
    triggers: ClassVar[tuple[str, ...]] = (
        "cpu",
        "procesador",
        "processor",
        "ram",
        "memoria",
        "memory",
        "disco",
        "disk",
        "almacenamiento",
        "storage",
        "sistema",
        "system",
        "system_status",
        "estado",
        "estado del sistema",
        "proceso",
        "procesos",
        "process",
        "processes",
    )
    priority: ClassVar[int] = 100

    def execute(self, query: str) -> PluginResult:
        """Collect the metrics requested by the query."""
        normalized = normalize_text(query)
        wants_cpu = self._requests(normalized, ("cpu", "procesador", "processor"))
        wants_memory = self._requests(normalized, ("ram", "memoria", "memory"))
        wants_disk = self._requests(normalized, ("disco", "disk", "almacenamiento", "storage"))
        wants_processes = self._requests(normalized, ("proceso", "procesos", "process", "processes"))
        if not any((wants_cpu, wants_memory, wants_disk, wants_processes)):
            wants_cpu = wants_memory = wants_disk = True

        try:
            report = self._build_report(wants_cpu, wants_memory, wants_disk, wants_processes)
        except (psutil.Error, OSError) as exc:
            logger.exception("Could not collect system metrics")
            return PluginResult(self.name, False, f"Could not read system metrics: {exc}")
        return PluginResult(self.name, True, report)

    @staticmethod
    def _requests(normalized_query: str, terms: tuple[str, ...]) -> bool:
        return any(
            re.search(rf"(?<!\w){re.escape(term)}(?!\w)", normalized_query) for term in terms
        )

    def _build_report(
        self,
        wants_cpu: bool,
        wants_memory: bool,
        wants_disk: bool,
        wants_processes: bool,
    ) -> str:
        sections: list[str] = []
        if wants_cpu:
            usage = psutil.cpu_percent(interval=0.25)
            cores = psutil.cpu_count(logical=True) or 1
            sections.append(f"CPU usage: {usage:.1f}% across {cores} logical core(s)")
        if wants_memory:
            memory = psutil.virtual_memory()
            sections.append(
                f"Memory: {format_bytes(memory.used)} used of {format_bytes(memory.total)} ({memory.percent:.1f}%)"
            )
        if wants_disk:
            anchor = Path.home().anchor or os.sep
            disk = psutil.disk_usage(anchor)
            sections.append(
                f"Disk {anchor}: {format_bytes(disk.free)} free of {format_bytes(disk.total)} "
                f"({disk.percent:.1f}% used)"
            )
        if wants_processes:
            sections.append("Top processes by memory:")
            sections.extend(
                f"  {name} (PID {pid}): {size}" for name, pid, size in self._top_processes(5)
            )
        return "\n".join(sections)

    @staticmethod
    def _top_processes(limit: int) -> list[tuple[str, int, str]]:
        entries: list[tuple[str, int, int]] = []
        for process in psutil.process_iter(["pid", "name", "memory_info"]):
            try:
                info = process.info
                memory = info.get("memory_info")
                if memory is None:
                    continue
                entries.append((info.get("name") or "unknown", int(info["pid"]), int(memory.rss)))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        entries.sort(key=lambda entry: entry[2], reverse=True)
        return [(name, pid, format_bytes(size)) for name, pid, size in entries[:limit]]


def format_bytes(value: float) -> str:
    """Format a byte count using binary units."""
    units = ("B", "KB", "MB", "GB", "TB")
    size = float(value)
    for unit in units:
        if size < 1024.0 or unit == units[-1]:
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} TB"
