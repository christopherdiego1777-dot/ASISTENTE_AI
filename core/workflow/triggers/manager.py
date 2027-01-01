"""Trigger Manager - Orchestrates all trigger types."""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import logging
import os
import threading
from collections.abc import Coroutine
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path
from typing import Any

from .cron import CronTrigger
from .file_watch import FileWatchTrigger
from .manual import ManualTrigger
from .plugin_event import PluginEventTrigger
from .webhook import WebhookTrigger

# Optional dependencies are detected without importing them at module level.
# The concrete classes are imported lazily at the call sites that use them.
HAS_APSCHEDULER = importlib.util.find_spec("apscheduler") is not None
HAS_WATCHDOG = importlib.util.find_spec("watchdog") is not None
HAS_FASTAPI = importlib.util.find_spec("fastapi") is not None

try:
    from fastapi.responses import JSONResponse
except ImportError:  # pragma: no cover - fastapi is optional
    JSONResponse = None  # type: ignore[assignment,misc]


logger = logging.getLogger(__name__)

# One save usually produces several events, which must start a single run.
FILE_EVENT_SETTLE_SECONDS = 0.5
# How late a scheduled run may start, for example after the computer wakes up.
CRON_MISFIRE_GRACE_SECONDS = 60


class TriggerManager:
    """Manages all workflow triggers.

    Workflows run on an event loop owned by the manager, in a background thread.
    The scheduler and the file observer call in from threads of their own, and
    the desktop application has no event loop to offer them.
    """
    
    def __init__(self, executor: Any, state_store: Any):
        self.executor = executor
        self.state_store = state_store
        self._triggers: dict[str, Any] = {}
        self._workflows: dict[str, Any] = {}
        self._scheduler = None
        self._file_observer = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None
        self._pending_files: dict[tuple[str, str], dict[str, Any]] = {}
    
    def register_workflow(self, workflow: Any) -> None:
        """Register a workflow and its triggers."""
        # Build every trigger first: an invalid one must not leave a half-registered workflow.
        triggers = [self._create_trigger(trigger_def, workflow.name) for trigger_def in workflow.triggers]
        self._workflows[workflow.name] = workflow
        for trigger in triggers:
            if trigger:
                self._triggers[f"{workflow.name}_{trigger.id}"] = trigger
    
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
                paths=[os.path.expanduser(path) for path in config.get("paths", [])],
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
        self._ensure_loop()
        
        if HAS_APSCHEDULER and self._scheduler is None:
            from apscheduler.schedulers.background import BackgroundScheduler
            self._scheduler = BackgroundScheduler()
            self._scheduler.start()
            self._schedule_cron_triggers()
        
        if HAS_WATCHDOG and self._file_observer is None:
            from watchdog.observers import Observer
            self._file_observer = Observer()
            self._file_observer.start()
            self._watch_file_triggers()
        
        for available, package, trigger_class in (
            (HAS_APSCHEDULER, "APScheduler", CronTrigger),
            (HAS_WATCHDOG, "watchdog", FileWatchTrigger),
        ):
            if not available and any(isinstance(t, trigger_class) for t in self._triggers.values()):
                logger.warning("Some workflow triggers will not fire because %s is not installed", package)
        
        # Webhook server would be started separately (FastAPI integration)
    
    def stop(self) -> None:
        """Stop all trigger listeners and cancel the workflows still running."""
        if self._scheduler is not None:
            self._scheduler.shutdown()
            self._scheduler = None
        
        if self._file_observer is not None:
            self._file_observer.stop()
            self._file_observer.join()
            self._file_observer = None
        
        if self._loop is not None and self._loop_thread is not None:
            with contextlib.suppress(Exception):
                asyncio.run_coroutine_threadsafe(self._cancel_running(), self._loop).result(timeout=5)
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._loop_thread.join(timeout=5)
            if not self._loop_thread.is_alive():
                self._loop.close()
            self._loop = None
            self._loop_thread = None
        self._pending_files.clear()
    
    def submit(self, coroutine: Coroutine[Any, Any, Any]) -> Future:
        """Run a coroutine on the manager's event loop from any other thread."""
        return asyncio.run_coroutine_threadsafe(coroutine, self._ensure_loop())
    
    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        if self._loop is None:
            self._loop = asyncio.new_event_loop()
            self._loop_thread = threading.Thread(
                target=self._loop.run_forever, name="workflow-loop", daemon=True
            )
            self._loop_thread.start()
        return self._loop
    
    @staticmethod
    async def _cancel_running() -> None:
        tasks = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    
    async def _run_triggered(self, workflow_name: str, data: dict) -> None:
        """Run a workflow nobody is waiting for, so failures must reach the log."""
        workflow = self._workflows.get(workflow_name)
        if workflow is None:
            logger.error("A trigger refers to the unknown workflow '%s'", workflow_name)
            return
        try:
            result = await self.executor.execute_workflow(workflow, data)
        except Exception:
            logger.exception("Workflow '%s' raised an unexpected error", workflow_name)
            return
        if result.get("success"):
            logger.info("Workflow '%s' completed (%s)", workflow_name, result.get("run_id"))
        else:
            logger.error(
                "Workflow '%s' failed (%s): %s", workflow_name, result.get("run_id"), result.get("error")
            )
    
    def _schedule_cron_triggers(self) -> None:
        """Schedule all cron triggers with APScheduler."""
        if not self._scheduler:
            return
        
        from apscheduler.triggers.base import BaseTrigger as APSchedulerTrigger
        
        class CronSchedule(APSchedulerTrigger):
            """Delegate to croniter.

            ``from_crontab`` counts weekdays from Monday, so "0 9 * * 1" would
            fire on Tuesdays instead of Mondays.
            """
            
            def __init__(self, trigger: CronTrigger) -> None:
                self.trigger = trigger
            
            def get_next_fire_time(self, previous_fire_time: datetime | None, now: datetime) -> datetime | None:
                after = (previous_fire_time or now).astimezone(self.trigger.tzinfo)
                return self.trigger.get_next_run_time(after)
        
        for trigger_key, trigger in self._triggers.items():
            if isinstance(trigger, CronTrigger) and trigger.enabled:
                self._scheduler.add_job(
                    self._fire_cron_trigger,
                    trigger=CronSchedule(trigger),
                    args=[trigger_key],
                    id=f"cron_{trigger_key}",
                    replace_existing=True,
                    coalesce=True,
                    misfire_grace_time=CRON_MISFIRE_GRACE_SECONDS,
                )
    
    def _fire_cron_trigger(self, trigger_key: str) -> None:
        """Hand a due trigger over from the scheduler thread to the event loop."""
        self.submit(self._execute_cron_trigger(trigger_key))
    
    async def _execute_cron_trigger(self, trigger_key: str) -> None:
        """Execute a cron-triggered workflow."""
        trigger = self._triggers.get(trigger_key)
        if not trigger or not trigger.enabled:
            return
        await self._run_triggered(trigger.workflow_name, {})
    
    def _watch_file_triggers(self) -> None:
        """Connect every file watch trigger to the file observer."""
        if not self._file_observer:
            return
        
        for trigger in self._triggers.values():
            if not isinstance(trigger, FileWatchTrigger) or not trigger.enabled:
                continue
            handler = self._create_file_watch_handler(trigger)
            # Windows can only watch directories, so a file is watched through its parent.
            folders = {
                (path, trigger.recursive) if os.path.isdir(path) else (str(Path(path).parent), False)
                for path in trigger.paths
            }
            for folder, recursive in folders:
                try:
                    self._file_observer.schedule(handler, folder, recursive=recursive)
                except OSError:
                    logger.exception("Could not watch '%s' for workflow '%s'", folder, trigger.workflow_name)
    
    def _create_file_watch_handler(self, trigger):
        """Create a file system event handler for a file watch trigger."""
        if not HAS_WATCHDOG:
            return None
        
        from watchdog.events import FileSystemEventHandler
        
        manager = self
        
        class TriggerEventHandler(FileSystemEventHandler):
            def on_any_event(self, event):
                event_type = event.event_type
                # A folder is "modified" whenever something inside it changes, which has its own event.
                if event.is_directory and event_type == "modified":
                    return
                
                # dest_path is only filled in for moved events.
                path = os.fsdecode(event.dest_path or event.src_path)
                if not trigger.matches_event(event_type, {"path": path}):
                    return
                
                data = {"event_type": event_type, "path": path, "is_directory": event.is_directory}
                manager._ensure_loop().call_soon_threadsafe(manager._queue_file_event, trigger, data)
        
        return TriggerEventHandler()
    
    def _queue_file_event(self, trigger: FileWatchTrigger, data: dict[str, Any]) -> None:
        """Merge the burst of events of one change into a single run."""
        key = (trigger.id, data["path"])
        if key in self._pending_files:
            # "created" followed by "modified" is still a new file.
            if data["event_type"] != "modified":
                self._pending_files[key] = data
            return
        self._pending_files[key] = data
        asyncio.get_running_loop().create_task(self._settle_file_event(trigger.workflow_name, key))
    
    async def _settle_file_event(self, workflow_name: str, key: tuple[str, str]) -> None:
        await asyncio.sleep(FILE_EVENT_SETTLE_SECONDS)
        await self._execute_file_trigger_workflow(workflow_name, self._pending_files.pop(key))
    
    async def _execute_file_trigger_workflow(self, workflow_name: str, event_data: dict) -> None:
        """Execute workflow triggered by file system event."""
        await self._run_triggered(workflow_name, event_data)
    
    def register_webhook(self, trigger: Any, app: Any) -> None:
        """Register webhook endpoint with FastAPI app."""
        if not HAS_FASTAPI:
            raise RuntimeError("FastAPI not available for webhook registration")
        
        from fastapi import HTTPException
        
        @app.api_route(trigger.path, methods=trigger.methods)
        async def webhook_endpoint(request):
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
            return {
                "success": bool(result.get("success")),
                "run_id": result.get("run_id"),
                "error": result.get("error"),
            }
        except Exception as e:
            return {"success": False, "error": str(e)}
    
    async def emit_event(self, plugin: str, event: str, event_data: dict = None) -> int:
        """Emit a plugin event to matching triggers."""
        triggered_count = 0
        
        for trigger in self._triggers.values():
            if (
                isinstance(trigger, PluginEventTrigger)
                and trigger.enabled
                and trigger.matches_event(plugin, {"event": event, "data": event_data})
            ):
                workflow = self._workflows.get(trigger.workflow_name)
                if workflow:
                    # Execute workflow
                    asyncio.create_task(self.executor.execute_workflow(
                        workflow,
                        {"event_data": event_data, "plugin": plugin, "event": event}
                    ))
                    triggered_count += 1
        
        return triggered_count


