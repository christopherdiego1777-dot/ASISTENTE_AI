"""Base Trigger Classes for Workflow DSL."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any
from uuid import uuid4


class TriggerType(str, Enum):
    """Supported trigger types."""
    CRON = "cron"
    FILE_WATCH = "file_watch"
    WEBHOOK = "webhook"
    MANUAL = "manual"
    PLUGIN_EVENT = "plugin_event"


@dataclass
class BaseTrigger(ABC):
    """Abstract base class for all triggers."""
    
    id: str = field(default_factory=lambda: f"trigger_{uuid4().hex[:8]}")
    name: str = ""
    description: str = ""
    workflow_name: str = ""
    enabled: bool = True
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    config: dict = field(default_factory=dict)
    
    @property
    @abstractmethod
    def trigger_type(self) -> str:
        """Get the trigger type."""
        pass
    
    @abstractmethod
    def matches_event(self, event_type: str, event_data: dict = None) -> bool:
        """Check if this trigger matches the given event."""
        pass
    
    @abstractmethod
    def get_next_run_time(self, after: datetime) -> datetime | None:
        """Get the next scheduled run time after the given time."""
        pass
    
    def enable(self) -> None:
        """Enable the trigger."""
        self.enabled = True
        self.updated_at = datetime.now()
    
    def disable(self) -> None:
        """Disable the trigger."""
        self.enabled = False
        self.updated_at = datetime.now()
    
    def to_dict(self) -> dict:
        """Serialize trigger to dictionary."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "workflow_name": self.workflow_name,
            "type": self.trigger_type,
            "enabled": self.enabled,
            "config": self.config,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }