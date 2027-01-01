"""Cron Trigger Implementation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import croniter


@dataclass
class CronTrigger:
    """Cron-based trigger that fires on a schedule."""
    
    expression: str
    timezone: str = "UTC"
    name: str = ""
    description: str = ""
    workflow_name: str = ""
    enabled: bool = True
    id: str = field(default_factory=lambda: f"trigger_{uuid4().hex[:8]}")
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    _cron: Any = field(default=None, repr=False)
    tzinfo: ZoneInfo = field(init=False, repr=False)
    
    def __post_init__(self):
        # Validate cron expression
        try:
            self._cron = croniter.croniter(self.expression, datetime.now())
        except (ValueError, KeyError) as e:
            raise ValueError(f"Invalid cron expression: {self.expression}") from e
        
        try:
            self.tzinfo = ZoneInfo(self.timezone)
        except (ValueError, OSError, KeyError) as e:
            raise ValueError(f"Unknown timezone: {self.timezone}") from e
        
        if not self.name:
            self.name = f"cron_{self.expression.replace(' ', '_').replace('*', 'star')}"
    
    @property
    def trigger_type(self) -> str:
        return "cron"
    
    @property
    def config(self) -> dict:
        return {
            "expression": self.expression,
            "timezone": self.timezone,
        }
    
    def matches_event(self, event_type: str, event_data: dict = None) -> bool:
        """Cron triggers don't match events - they're time-based."""
        return False
    
    def get_next_run_time(self, after: datetime) -> datetime:
        """Get the next scheduled run time after the given datetime."""
        try:
            cron = croniter.croniter(self.expression, after)
            return cron.get_next(datetime)
        except Exception:
            return None
    
    def get_next_run_times(self, after: datetime, count: int = 5) -> list:
        """Get the next N scheduled run times."""
        times = []
        cron = croniter.croniter(self.expression, after)
        for _ in range(count):
            times.append(cron.get_next(datetime))
        return times
    
    def to_dict(self) -> dict:
        """Serialize trigger to dictionary."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "workflow_name": self.workflow_name,
            "type": "cron",
            "enabled": self.enabled,
            "config": {
                "expression": self.expression,
                "timezone": self.timezone,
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


