"""Trigger Manager - Orchestrates all trigger types."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4

from .base import BaseTrigger, TriggerType
from .cron import CronTrigger
from .file_watch import FileWatchTrigger
from .webhook import WebhookTrigger
from .manual import ManualTrigger
from .plugin_event import PluginEventTrigger

try:
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger as APSchedulerCronTrigger
    HAS_APSCHEDULER = True
except ImportError:
    HAS_APSCHEDULER = False

try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler
    HAS_WATCHDOG = True
except ImportError:
    HAS_WATCHDOG = False

try:
    from fastapi import FastAPI, Request, HTTPException
    from fastapi.responses import JSONResponse
    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False


class TriggerManager:
    """Manages all workflow triggers."""
    
    def __init__(self, executor: Any, state_store: Any):
        self.executor = executor
        self.state_store = state_store
        self._triggers: dict[str, Any] = {}
        self._workflows: dict[str, Any] = {}
        self._scheduler = None
        self._file_observer = None
        self._webhook_app = None
        
        # Initialize schedulers
        if HAS_APSCHEDULER:
            from apscheduler.schedulers.asyncio import AsyncIOScheduler
            self._scheduler = AsyncIOScheduler()
        
        if HAS_WATCHDOG:
            from watchdog.observers import Observer
            self._file_observer = Observer()
    
    def register_workflow(self, workflow: Any) -> None:
        """Register a workflow and its triggers."""
        self._workflows[workflow.name] = workflow
        
        for trigger_def in workflow.triggers:
            trigger = self._create_trigger(trigger_def, workflow.name)
            if trigger:
                trigger.workflow_name = workflow.name
                trigger_id = f"{workflow.name}_{trigger.id}"
                self._triggers[trigger_id] = trigger
    
    def _create_trigger(self, trigger_def: Any, workflow_name: str) -> Any:
        """Create trigger instance from definition (dict or pydantic model)."""
        # Handle both dict and pydantic model
        if hasattr(trigger_def, "model_dump"):
            # Pydantic model - convert to dict
            trigger_dict = trigger_def.model_dump()
            trigger_type = trigger_dict.get("type", "manual")
            if hasattr(trigger_type, "value"):
                trigger_type = trigger_type.value
            config = trigger_dict.get("config", {})
            enabled = trigger_dict.get("enabled", True)
        else:
            # Dict
            trigger_type = trigger_def.get("type", "manual")
            config = trigger_def.get("config", {})
            enabled = trigger_def.get("enabled", True)
        
        # Handle config being a pydantic model
        if hasattr(config, "model_dump"):
            config = config.model_dump()
        
        if trigger_type == "cron":
            return CronTrigger(
                expression=config.get("expression", "0 * * * *"),
                timezone=config.get("timezone", "UTC"),
                workflow_name=workflow_name,
                enabled=enabled,
            )
        elif trigger_type == "file_watch":
            return FileWatchTrigger(
                paths=config.get("paths", []),
                events=config.get("events", ["created", "modified"]),
                recursive=config.get("recursive", True),
                workflow_name=workflow_name,
                enabled=enabled,
            )
        elif trigger_type == "webhook":
            return WebhookTrigger(
                path=config.get("path", "/webhook"),
                secret=config.get("secret"),
                methods=config.get("methods", ["POST"]),
                workflow_name=workflow_name,
                enabled=enabled,
            )
        elif trigger_type == "manual":
            return ManualTrigger(
                workflow_name=workflow_name,
                enabled=enabled,
            )
        elif trigger_type == "plugin_event":
            return PluginEventTrigger(
                plugin=config.get("plugin", ""),
                event=config.get("event", ""),
                filter=config.get("filter"),
                workflow_name=workflow_name,
                enabled=enabled,
            )
        return None
    
    def get_trigger(self, trigger_id: str) -> Any | None:
        """Get trigger by ID."""
        return self._triggers.get(trigger_id)
    
    def get_triggers_for_workflow(self, workflow_name: str) -> list:
        """Get all triggers for a workflow."""
        return [t for t in self._triggers.values() if t.workflow_name == workflow_name]
    
    def start(self) -> None:
        """Start all trigger listeners."""
        # Start cron scheduler
        if self._scheduler:
            self._scheduler.start()
            self._schedule_cron_triggers()
        
        # Start file watcher
        if self._file_observer:
            self._file_observer.start()
        
        # Webhook server would be started separately (FastAPI integration)
    
    def stop(self) -> None:
        """Stop all trigger listeners."""
        if self._scheduler:
            self._scheduler.shutdown()
        
        if self._file_observer:
            self._file_observer.stop()
            self._file_observer.join()
    
    def _schedule_cron_triggers(self) -> None:
        """Schedule all cron triggers with APScheduler."""
        if not self._scheduler:
            return
        
        from apscheduler.triggers.cron import CronTrigger as APSchedulerCronTrigger
        
        for trigger_id, trigger in self._triggers.items():
            if isinstance(trigger, CronTrigger) and trigger.enabled:
                self._scheduler.add_job(
                    self._execute_cron_trigger,
                    trigger=APSchedulerCronTrigger.from_crontab(
                        trigger.expression,
                        timezone=trigger.timezone
                    ),
                    args=[trigger.id],
                    id=f"cron_{trigger.id}",
                    replace_existing=True,
                )
    
    async def _execute_cron_trigger(self, trigger_id: str) -> None:
        """Execute a cron-triggered workflow."""
        trigger = self._triggers.get(trigger_id)
        if not trigger or not trigger.enabled:
            return
        
        # Find workflow
        workflow = self._workflows.get(trigger.workflow_name)
        if not workflow:
            return
        
        # Execute workflow
        try:
            await self.executor.execute_workflow(
                workflow,
                trigger.variables if hasattr(trigger, 'variables') else {}
            )
        except Exception:
            pass
    
    def _create_file_watch_handler(self, trigger):
        """Create a file system event handler for a file watch trigger."""
        if not HAS_WATCHDOG:
            return None
        
        from watchdog.events import FileSystemEventHandler
        
        class TriggerEventHandler(FileSystemEventHandler):
            def __init__(self, trigger, trigger_manager):
                self.trigger = trigger
                self.trigger_manager = trigger_manager
            
            def on_any_event(self, event):
                if not self.trigger.enabled:
                    return
                
                # Check if event type matches
                event_type_map = {
                    "created": "created",
                    "modified": "modified",
                    "deleted": "deleted",
                    "moved": "moved",
                }
                
                event_type = event_type_map.get(event.event_type, event.event_type)
                if event_type not in self.trigger.events:
                    return
                
                # Check path matches
                event_path = event.src_path
                if hasattr(event, 'dest_path'):
                    event_path = event.dest_path  # For moved events
                
                if not self.trigger.matches_event(event_type, {"path": event_path}):
                    return
                
                # Execute workflow
                workflow = self.trigger_manager._workflows.get(self.trigger.workflow_name)
                if workflow:
                    # Execute asynchronously
                    import asyncio
                    asyncio.create_task(self.trigger_manager._execute_file_trigger_workflow(
                        self.trigger.workflow_name,
                        {
                            "event_type": event_type,
                            "path": event_path,
                            "is_directory": event.is_directory,
                        }
                    ))
        
        return TriggerEventHandler(trigger, self)
    
    async def _execute_file_trigger_workflow(self, workflow_name: str, event_data: dict) -> None:
        """Execute workflow triggered by file system event."""
        workflow = self._workflows.get(workflow_name)
        if not workflow:
            return
        
        try:
            await self.executor.execute_workflow(workflow, event_data)
        except Exception:
            pass
    
    def register_webhook(self, trigger: Any, app: Any) -> None:
        """Register webhook endpoint with FastAPI app."""
        if not HAS_FASTAPI:
            raise RuntimeError("FastAPI not available for webhook registration")
        
        from fastapi import Request, HTTPException
        
        @app.api_route(trigger.path, methods=trigger.methods)
        async def webhook_endpoint(request: Request):
            # Verify signature
            if trigger.secret:
                body = await request.body()
                signature = request.headers.get("X-Hub-Signature-256", "")
                if not trigger.verify_signature(body, signature):
                    raise HTTPException(status_code=401, detail="Invalid signature")
            
            # Parse payload
            payload = await trigger.parse_payload(await request.body())
            
            # Find workflow
            workflow = self._workflows.get(trigger.workflow_name)
            if not workflow:
                return JSONResponse({"error": "Workflow not found"}, status_code=404)
            
            # Execute workflow
            try:
                result = await self.executor.execute_workflow(workflow, payload)
                return JSONResponse({"success": True, "run_id": result.get("run_id")})
            except Exception as e:
                return JSONResponse({"error": str(e)}, status_code=500)
        
        return webhook_endpoint
    
    async def trigger_manual(self, workflow_name: str, input_data: dict = None) -> dict:
        """Manually trigger a workflow."""
        # Find manual trigger for workflow
        trigger = None
        for t in self._triggers.values():
            if isinstance(t, ManualTrigger) and t.workflow_name == workflow_name:
                trigger = t
                break
        
        if not trigger:
            return {"success": False, "error": "No manual trigger found for workflow"}
        
        # Find workflow
        workflow = self._workflows.get(workflow_name)
        if not workflow:
            return {"success": False, "error": "Workflow not found"}
        
        # Execute workflow
        try:
            result = await self.executor.execute_workflow(workflow, input_data or {})
            return {"success": True, "run_id": result.get("run_id")}
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    async def emit_event(self, plugin: str, event: str, event_data: dict = None) -> int:
        """Emit a plugin event to matching triggers."""
        triggered_count = 0
        
        for trigger in self._triggers.values():
            if isinstance(trigger, PluginEventTrigger) and trigger.enabled:
                if trigger.matches_event(plugin, {"event": event, "data": event_data}):
                    workflow = self._workflows.get(trigger.workflow_name)
                    if workflow:
                        # Execute workflow
                        import asyncio
                        asyncio.create_task(self.executor.execute_workflow(
                            workflow,
                            {"event_data": event_data, "plugin": plugin, "event": event}
                        ))
                        triggered_count += 1
        
        return triggered_count


from uuid import uuid4