"""Trigger System for Workflow DSL."""

from __future__ import annotations

from .base import BaseTrigger, TriggerType
from .cron import CronTrigger
from .file_watch import FileWatchTrigger
from .manager import TriggerManager
from .manual import ManualTrigger
from .plugin_event import PluginEventTrigger
from .webhook import WebhookTrigger

__all__ = [
    "BaseTrigger",
    "TriggerType",
    "CronTrigger",
    "FileWatchTrigger",
    "WebhookTrigger",
    "ManualTrigger",
    "PluginEventTrigger",
    "TriggerManager",
]