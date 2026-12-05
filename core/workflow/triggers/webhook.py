"""Webhook Trigger Implementation."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4

from .base import BaseTrigger, TriggerType


@dataclass
class WebhookTriggerConfig:
    """Configuration for webhook trigger."""
    path: str
    secret: str | None = None
    methods: list[str] = field(default_factory=lambda: ["POST"])


@dataclass
class WebhookTrigger:
    """Webhook trigger that fires on HTTP requests."""
    
    path: str
    secret: str | None = None
    methods: list[str] = field(default_factory=lambda: ["POST"])
    name: str = ""
    description: str = ""
    workflow_name: str = ""
    enabled: bool = True
    id: str = field(default_factory=lambda: f"trigger_{uuid4().hex[:8]}")
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    
    def __post_init__(self):
        # Validate path starts with /
        if not self.path.startswith("/"):
            raise ValueError("Webhook path must start with /")
        
        # Validate methods
        valid_methods = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}
        for method in self.methods:
            if method.upper() not in valid_methods:
                raise ValueError(f"Invalid HTTP method: {method}. Valid: {valid_methods}")
        
        # Normalize methods
        self.methods = [m.upper() for m in self.methods]
        
        if not self.name:
            self.name = f"webhook_{self.path.replace('/', '_').strip('_')}"
    
    @property
    def trigger_type(self) -> str:
        return "webhook"
    
    @property
    def config(self) -> dict:
        return {
            "path": self.path,
            "secret": self.secret,
            "methods": self.methods,
        }
    
    @config.setter
    def config(self, value: dict) -> None:
        if "path" in value:
            if not value["path"].startswith("/"):
                raise ValueError("Webhook path must start with /")
            self.path = value["path"]
        if "secret" in value:
            self.secret = value["secret"]
        if "methods" in value:
            valid_methods = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}
            for method in value["methods"]:
                if method.upper() not in valid_methods:
                    raise ValueError(f"Invalid HTTP method: {method}")
            self.methods = [m.upper() for m in value["methods"]]
        self.updated_at = datetime.now()
    
    def verify_signature(self, payload: bytes, signature: str) -> bool:
        """Verify HMAC signature for webhook payload."""
        if not self.secret:
            return True  # No secret configured, accept all
        
        expected = hmac.new(
            self.secret.encode(),
            payload,
            hashlib.sha256
        ).hexdigest()
        
        # Compare signatures securely
        return hmac.compare_digest(signature, expected)
    
    def parse_payload(self, payload: bytes) -> dict:
        """Parse webhook payload as JSON."""
        import json
        try:
            return json.loads(payload.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise ValueError(f"Invalid webhook payload: {e}")
    
    def matches_event(self, event_type: str, event_data: dict = None) -> bool:
        """Webhook triggers don't match events - they're HTTP-based."""
        return False
    
    def get_next_run_time(self, after: datetime) -> None:
        """Webhook triggers don't have scheduled run times."""
        return None
    
    def to_dict(self) -> dict:
        """Serialize trigger to dictionary."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "workflow_name": self.workflow_name,
            "type": "webhook",
            "enabled": self.enabled,
            "config": {
                "path": self.path,
                "secret": self.secret,
                "methods": self.methods,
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