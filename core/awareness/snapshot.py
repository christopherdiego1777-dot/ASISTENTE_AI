"""Collect a structured picture of the machine and diff two snapshots."""

from __future__ import annotations

import logging
import os
import platform
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil

logger = logging.getLogger(__name__)

_SKIP_DIRECTORIES = frozenset(
    {
        ".cache",
        ".git",
        ".venv",
        ".pytest_cache",
        "__pycache__",
        "appdata",
        "library",
        "node_modules",
        "site-packages",
        "venv",
    }
)


@dataclass(frozen=True, slots=True)
class SoftwareEntry:
    """One installed application discovered from the system registry."""

    name: str
    version: str = ""
    publisher: str = ""


@dataclass(frozen=True, slots=True)
class RecentFile:
    """A user file modified inside the awareness window."""

    path: str
    modified: float
    size: int


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Immutable picture of the machine taken at one point in time."""

    captured_at: str
    hostname: str
    username: str
    os_name: str
    os_version: str
    python_version: str
    cpu_count: int
    memory_total: int
    disk_total: int
    disk_free: int
    software: tuple[SoftwareEntry, ...] = ()
    recent_files: tuple[RecentFile, ...] = ()
    top_processes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "captured_at": self.captured_at,
            "hostname": self.hostname,
            "username": self.username,
            "os_name": self.os_name,
            "os_version": self.os_version,
            "python_version": self.python_version,
            "cpu_count": self.cpu_count,
            "memory_total": self.memory_total,
            "disk_total": self.disk_total,
            "disk_free": self.disk_free,
            "software": [
                {"name": item.name, "version": item.version, "publisher": item.publisher}
                for item in self.software
            ],
            "recent_files": [
                {"path": item.path, "modified": item.modified, "size": item.size}
                for item in self.recent_files
            ],
            "top_processes": list(self.top_processes),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Snapshot:
        return cls(
            captured_at=str(data.get("captured_at", "")),
            hostname=str(data.get("hostname", "")),
            username=str(data.get("username", "")),
            os_name=str(data.get("os_name", "")),
            os_version=str(data.get("os_version", "")),
            python_version=str(data.get("python_version", "")),
            cpu_count=int(data.get("cpu_count", 0) or 0),
            memory_total=int(data.get("memory_total", 0) or 0),
            disk_total=int(data.get("disk_total", 0) or 0),
            disk_free=int(data.get("disk_free", 0) or 0),
            software=tuple(
                SoftwareEntry(
                    name=str(item.get("name", "")),
                    version=str(item.get("version", "")),
                    publisher=str(item.get("publisher", "")),
                )
                for item in data.get("software", [])
                if item.get("name")
            ),
            recent_files=tuple(
                RecentFile(
                    path=str(item.get("path", "")),
                    modified=float(item.get("modified", 0) or 0),
                    size=int(item.get("size", 0) or 0),
                )
                for item in data.get("recent_files", [])
                if item.get("path")
            ),
            top_processes=tuple(str(name) for name in data.get("top_processes", []) if name),
        )


@dataclass(frozen=True, slots=True)
class ChangeSet:
    """Differences between two snapshots, ready to be explained to the user."""

    new_software: tuple[str, ...] = ()
    removed_software: tuple[str, ...] = ()
    new_files: tuple[str, ...] = ()
    disk_free_delta: int = 0
    os_changed: bool = False
    memory_changed: bool = False
    is_first_run: bool = False

    @property
    def has_changes(self) -> bool:
        return bool(
            self.is_first_run
            or self.new_software
            or self.removed_software
            or self.new_files
            or self.os_changed
            or self.memory_changed
            or self.disk_free_delta
        )


def collect_snapshot(
    *,
    recent_days: int = 7,
    max_recent_files: int = 40,
    include_software: bool = True,
    include_processes: bool = True,
    include_files: bool = True,
) -> Snapshot:
    """Collect a best-effort snapshot; every section fails soft."""
    now = datetime.now(timezone.utc)
    memory_total = 0
    disk_total = 0
    disk_free = 0
    try:
        memory_total = int(psutil.virtual_memory().total)
    except Exception:  # pragma: no cover - defensive
        logger.debug("Could not read memory information", exc_info=True)
    try:
        disk = psutil.disk_usage(Path.home().anchor or os.sep)
        disk_total = int(disk.total)
        disk_free = int(disk.free)
    except Exception:  # pragma: no cover - defensive
        logger.debug("Could not read disk information", exc_info=True)

    software: tuple[SoftwareEntry, ...] = ()
    if include_software:
        try:
            software = _collect_software()
        except Exception:  # pragma: no cover - defensive
            logger.debug("Could not enumerate installed software", exc_info=True)

    recent_files: tuple[RecentFile, ...] = ()
    if include_files:
        try:
            recent_files = collect_recent_files(days=recent_days, limit=max_recent_files)
        except Exception:  # pragma: no cover - defensive
            logger.debug("Could not scan recent files", exc_info=True)

    processes: tuple[str, ...] = ()
    if include_processes:
        try:
            processes = _collect_top_processes()
        except Exception:  # pragma: no cover - defensive
            logger.debug("Could not enumerate processes", exc_info=True)

    return Snapshot(
        captured_at=now.isoformat(timespec="seconds"),
        hostname=platform.node() or "unknown",
        username=os.environ.get("USERNAME") or os.environ.get("USER") or "usuario",
        os_name=platform.system() or "unknown",
        os_version=platform.release() or platform.version(),
        python_version=platform.python_version(),
        cpu_count=int(psutil.cpu_count(logical=True) or 1),
        memory_total=memory_total,
        disk_total=disk_total,
        disk_free=disk_free,
        software=software,
        recent_files=recent_files,
        top_processes=processes,
    )


def collect_recent_files(
    *,
    days: int = 7,
    limit: int = 40,
    roots: tuple[Path, ...] | None = None,
    max_depth: int = 3,
) -> tuple[RecentFile, ...]:
    """Return the most recently modified user files under the usual folders."""
    home = Path.home()
    search_roots = roots or (home / "Desktop", home / "Documents", home / "Downloads")
    cutoff = time.time() - days * 86400
    found: list[RecentFile] = []
    for root in search_roots:
        if not root.is_dir():
            continue
        stack: list[tuple[Path, int]] = [(root, 0)]
        while stack:
            current, depth = stack.pop()
            try:
                with os.scandir(current) as entries:
                    for entry in entries:
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                name = entry.name.casefold()
                                if depth < max_depth and name not in _SKIP_DIRECTORIES and not name.startswith("."):
                                    stack.append((Path(entry.path), depth + 1))
                            elif entry.is_file(follow_symlinks=False):
                                stat = entry.stat(follow_symlinks=False)
                                if stat.st_mtime >= cutoff:
                                    found.append(
                                        RecentFile(
                                            path=entry.path,
                                            modified=float(stat.st_mtime),
                                            size=int(stat.st_size),
                                        )
                                    )
                        except OSError:
                            continue
            except OSError:
                continue
    found.sort(key=lambda item: item.modified, reverse=True)
    return tuple(found[:limit])


def diff_snapshots(previous: Snapshot | None, current: Snapshot) -> ChangeSet:
    """Compare two snapshots and return the meaningful differences."""
    if previous is None:
        return ChangeSet(
            new_software=tuple(item.name for item in current.software[:5]),
            is_first_run=True,
        )

    old_names = {item.name.casefold() for item in previous.software}
    new_names = {item.name.casefold() for item in current.software}
    added = tuple(
        sorted(
            {item.name for item in current.software if item.name.casefold() not in old_names},
            key=str.casefold,
        )[:10]
    )
    removed = tuple(
        sorted(
            {item.name for item in previous.software if item.name.casefold() not in new_names},
            key=str.casefold,
        )[:10]
    )
    old_files = {item.path for item in previous.recent_files}
    new_files = tuple(item.path for item in current.recent_files if item.path not in old_files)[:10]

    return ChangeSet(
        new_software=added,
        removed_software=removed,
        new_files=new_files,
        disk_free_delta=current.disk_free - previous.disk_free,
        os_changed=(previous.os_name, previous.os_version) != (current.os_name, current.os_version),
        memory_changed=previous.memory_total != current.memory_total,
    )


def _collect_software() -> tuple[SoftwareEntry, ...]:
    if sys.platform != "win32":
        return ()
    try:
        import winreg
    except ImportError:  # pragma: no cover - non-Windows
        return ()

    locations = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        ),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    seen: dict[str, SoftwareEntry] = {}
    for hive, path in locations:
        try:
            key = winreg.OpenKey(hive, path)
        except OSError:
            continue
        try:
            index = 0
            while True:
                try:
                    subkey_name = winreg.EnumKey(key, index)
                except OSError:
                    break
                index += 1
                try:
                    subkey = winreg.OpenKey(key, subkey_name)
                except OSError:
                    continue
                try:
                    name = _registry_value(winreg, subkey, "DisplayName")
                    if not name:
                        continue
                    normalized = name.casefold()
                    if normalized in seen:
                        continue
                    seen[normalized] = SoftwareEntry(
                        name=name,
                        version=_registry_value(winreg, subkey, "DisplayVersion"),
                        publisher=_registry_value(winreg, subkey, "Publisher"),
                    )
                finally:
                    winreg.CloseKey(subkey)
        finally:
            winreg.CloseKey(key)
    ordered = sorted(seen.values(), key=lambda item: item.name.casefold())
    return tuple(ordered[:500])


def _registry_value(winreg: Any, key: Any, name: str) -> str:
    try:
        value, _kind = winreg.QueryValueEx(key, name)
    except OSError:
        return ""
    return str(value).strip()


def _collect_top_processes(limit: int = 8) -> tuple[str, ...]:
    entries: list[tuple[int, str]] = []
    for process in psutil.process_iter(["name", "memory_info"]):
        try:
            info = process.info
            memory = info.get("memory_info")
            name = info.get("name") or ""
            if memory is not None and name:
                entries.append((int(memory.rss), name))
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    entries.sort(reverse=True)
    unique: list[str] = []
    seen: set[str] = set()
    for _size, name in entries:
        if name.casefold() in seen:
            continue
        seen.add(name.casefold())
        unique.append(name)
        if len(unique) >= limit:
            break
    return tuple(unique)
