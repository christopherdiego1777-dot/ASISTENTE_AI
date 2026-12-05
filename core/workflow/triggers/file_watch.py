"""File Watch Trigger Implementation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from .base import BaseTrigger, TriggerType


@dataclass
class FileWatchTrigger:
    """File system watch trigger that fires on file system events."""
    
    paths: list[str]
    events: list[str] = field(default_factory=lambda: ["created", "modified", "deleted"])
    recursive: bool = True
    name: str = ""
    description: str = ""
    workflow_name: str = ""
    enabled: bool = True
    id: str = field(default_factory=lambda: f"trigger_{uuid4().hex[:8]}")
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    _config: dict = field(default_factory=dict, repr=False)
    _validate_paths: bool = field(default=True, repr=False)
    
    TRIGGER_TYPE = "file_watch"
    
    def __post_init__(self):
        # Validate paths exist (only if validation enabled)
        if self._validate_paths:
            for path in self.paths:
                if not Path(path).exists():
                    raise ValueError(f"Path does not exist: {path}")
        
        # Validate events
        valid_events = {"created", "modified", "deleted", "moved", "attrib"}
        for event in self.events:
            if event not in valid_events:
                raise ValueError(f"Invalid event type: {event}. Valid: {valid_events}")
        
        if not self.name:
            self.name = f"file_watch_{'_'.join(self.paths)}"
        
        # Ensure config matches attributes
        self._config = {
            "paths": self.paths,
            "events": self.events,
            "recursive": self.recursive,
        }
    
    @property
    def trigger_type(self) -> str:
        return "file_watch"
    
    @property
    def config(self) -> dict:
        return {
            "paths": self.paths,
            "events": self.events,
            "recursive": self.recursive,
        }
    
    @config.setter
    def config(self, value: dict) -> None:
        if "paths" in value:
            for path in value["paths"]:
                if not Path(path).exists():
                    raise ValueError(f"Path does not exist: {path}")
            self.paths = value["paths"]
        if "events" in value:
            valid_events = {"created", "modified", "deleted", "moved", "attrib"}
            for event in value["events"]:
                if event not in valid_events:
                    raise ValueError(f"Invalid event type: {event}. Valid: {valid_events}")
            self.events = value["events"]
        if "recursive" in value:
            self.recursive = value["recursive"]
        self.updated_at = datetime.now()
    
    def matches_event(self, event_type: str, event_data: dict = None) -> bool:
        """Check if this trigger matches the given file system event."""
        if not self.enabled:
            return False
        
        if event_type not in self.events:
            return False
        
        if event_data and "path" in event_data:
            event_path = Path(event_data["path"])
            for watch_path in self.paths:
                watch_path_obj = Path(watch_path)
                try:
                    # Check if event path is under watched path
                    event_path.relative_to(watch_path_obj)
                    return True
                except ValueError:
                    continue
            return False
        
        return True
    
    def get_next_run_time(self, after: datetime) -> None:
        """File watch triggers don't have scheduled run times."""
        return None
    
    def to_dict(self) -> dict:
        """Serialize trigger to dictionary."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "workflow_name": self.workflow_name,
            "type": "file_watch",
            "enabled": self.enabled,
            "config": {
                "paths": self.paths,
                "events": self.events,
                "recursive": self.recursive,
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