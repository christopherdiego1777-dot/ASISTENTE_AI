"""Manual Trigger Implementation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4

from .base import BaseTrigger, TriggerType


@dataclass
class ManualTrigger:
    """Manual trigger that fires on explicit invocation."""
    
    name: str = ""
    description: str = ""
    workflow_name: str = ""
    enabled: bool = True
    id: str = field(default_factory=lambda: f"trigger_{uuid4().hex[:8]}")
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    
    def __post_init__(self):
        if not self.name:
            self.name = "manual_trigger"
    
    @property
    def trigger_type(self) -> str:
        return "manual"
    
    @property
    def config(self) -> dict:
        return {}
    
    @config.setter
    def config(self, value: dict) -> None:
        self.updated_at = datetime.now()
    
    def matches_event(self, event_type: str, event_data: dict = None) -> bool:
        """Manual triggers only match manual invocation."""
        return event_type == "manual"
    
    def get_next_run_time(self, after: datetime) -> None:
        """Manual triggers don't have scheduled run times."""
        return None
    
    def invoke(self, input_data: dict = None) -> dict:
        """Invoke the manual trigger with input data."""
        return {
            "triggered": True,
            "trigger_id": self.id,
            "input": input_data or {},
            "timestamp": datetime.now().isoformat(),
        }
    
    def to_dict(self) -> dict:
        """Serialize trigger to dictionary."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "workflow_name": self.workflow_name,
            "type": "manual",
            "enabled": self.enabled,
            "config": {},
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