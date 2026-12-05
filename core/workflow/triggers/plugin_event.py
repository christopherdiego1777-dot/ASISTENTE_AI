"""Plugin Event Trigger Implementation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4

from .base import BaseTrigger, TriggerType


@dataclass
class PluginEventTriggerConfig:
    """Configuration for plugin event trigger."""
    plugin: str
    event: str
    filter: dict | None = None


@dataclass
class PluginEventTrigger:
    """Trigger that fires on plugin events."""
    
    plugin: str
    event: str
    filter: dict | None = None
    name: str = ""
    description: str = ""
    workflow_name: str = ""
    enabled: bool = True
    id: str = field(default_factory=lambda: f"trigger_{uuid4().hex[:8]}")
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    
    def __post_init__(self):
        if not self.name:
            self.name = f"plugin_event_{self.plugin}_{self.event}"
    
    @property
    def trigger_type(self) -> str:
        return "plugin_event"
    
    @property
    def config(self) -> dict:
        return {
            "plugin": self.plugin,
            "event": self.event,
            "filter": self.filter,
        }
    
    @config.setter
    def config(self, value: dict) -> None:
        if "plugin" in value:
            self.plugin = value["plugin"]
        if "event" in value:
            self.event = value["event"]
        if "filter" in value:
            self.filter = value["filter"]
        self.updated_at = datetime.now()
    
    def matches_event(self, event_type: str, event_data: dict = None) -> bool:
        """Check if this trigger matches the given plugin event.
        
        Args:
            event_type: The plugin name that emitted the event
            event_data: Dict containing 'event' (event name) and optional 'data'
        """
        if not self.enabled:
            return False
        
        # Check plugin name
        if event_type != self.plugin:
            return False
        
        # Check event name from event_data
        if event_data and "event" in event_data:
            if event_data["event"] != self.event:
                return False
        
        # Apply filter if configured
        if self.filter and event_data:
            # Filter applies to the data portion
            data = event_data.get("data", event_data)
            for key, value in self.filter.items():
                if data.get(key) != value:
                    return False
        
        return True
    
    def get_next_run_time(self, after: datetime) -> None:
        """Plugin event triggers don't have scheduled run times."""
        return None
    
    def to_dict(self) -> dict:
        """Serialize trigger to dictionary."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "workflow_name": self.workflow_name,
            "type": "plugin_event",
            "enabled": self.enabled,
            "config": {
                "plugin": self.plugin,
                "event": self.event,
                "filter": self.filter,
            },
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }
    
    def enable(self) -> None:
        self.enabled = True
        self.updated_at = datetime.now()
    
    def disable(self) -> None:
        self.enabled = False
        self.updated_at = datetime.now()


from uuid import uuid4