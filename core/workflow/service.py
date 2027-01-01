"""Connects workflow files with the running assistant."""

from __future__ import annotations

import logging
from concurrent.futures import TimeoutError as FutureTimeoutError
from pathlib import Path
from typing import Any

from .executor import WorkflowExecutor
from .parser import WorkflowParseError, WorkflowParser
from .state_store import WorkflowStateStore
from .triggers import TriggerManager

logger = logging.getLogger(__name__)


class WorkflowService:
    """Load the workflows of a directory, listen to their triggers and run them on request.

    Args:
        directory: Directory scanned for ``.yaml`` and ``.yml`` files.
        db_path: SQLite file that stores the history of runs.
        llm: Client used by ``llm_call`` steps.
    """

    def __init__(self, directory: Path, db_path: Path, llm: Any = None) -> None:
        self._directory = Path(directory)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        store = WorkflowStateStore(db_path)
        executor = WorkflowExecutor(state_store=store)
        if llm is not None:
            executor.set_llm_client(llm)
        self._manager = TriggerManager(executor, store)
        self._names: list[str] = []

    @property
    def names(self) -> tuple[str, ...]:
        """Names of the loaded workflows."""
        return tuple(self._names)

    def load(self) -> int:
        """Register every valid workflow file and return how many were loaded."""
        if not self._directory.is_dir():
            return 0
        parser = WorkflowParser()
        paths = (path for path in self._directory.iterdir() if path.suffix.lower() in {".yaml", ".yml"})
        for path in sorted(paths):
            try:
                workflow = parser.parse_file(path)
                validation = parser.validate(workflow)
                if not validation.valid:
                    raise WorkflowParseError("; ".join(validation.errors))
                if workflow.name in self._names:
                    raise WorkflowParseError(f"the name '{workflow.name}' is already in use")
                self._manager.register_workflow(workflow)
            except (WorkflowParseError, ValueError, OSError) as exc:
                logger.error("Skipping workflow file %s: %s", path.name, exc)
                continue
            self._names.append(workflow.name)
        logger.info("Loaded %d workflow(s): %s", len(self._names), ", ".join(self._names) or "none")
        return len(self._names)

    def start(self) -> None:
        """Start listening to schedules and file changes."""
        if self._names:
            self._manager.start()

    def stop(self) -> None:
        """Stop the triggers and cancel the workflows still running."""
        self._manager.stop()

    def run(self, name: str, data: dict | None = None, *, timeout: float | None = None) -> dict | None:
        """Run a workflow that has a manual trigger and return its result.

        Returns None when it is still running after ``timeout`` seconds; it
        keeps running in the background.
        """
        future = self._manager.submit(self._manager.trigger_manual(name, data))
        try:
            return future.result(timeout=timeout)
        except FutureTimeoutError:
            return None
