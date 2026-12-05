"""Awareness subsystem: understand the PC, remember sessions, build a briefing."""

from __future__ import annotations

from .activity import ActivitySample, ActivityTracker, sample_foreground
from .briefing import Briefing, build_briefing
from .snapshot import (
    ChangeSet,
    RecentFile,
    Snapshot,
    SoftwareEntry,
    collect_recent_files,
    collect_snapshot,
    diff_snapshots,
)
from .store import AwarenessStore

__all__ = [
    "ActivitySample",
    "ActivityTracker",
    "AwarenessStore",
    "Briefing",
    "ChangeSet",
    "RecentFile",
    "Snapshot",
    "SoftwareEntry",
    "build_briefing",
    "collect_recent_files",
    "collect_snapshot",
    "diff_snapshots",
    "sample_foreground",
]
