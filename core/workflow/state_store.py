"""Workflow State Store - SQLite-backed persistence for workflow execution state."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4


class _RunProxy:
    """Proxy to allow attribute access on workflow run dict."""
    def __init__(self, data: dict):
        self._data = data
    
    def __getattr__(self, name: str) -> Any:
        if name in self._data:
            return self._data[name]
        raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")
    
    def __getitem__(self, key: str) -> Any:
        return self._data[key]
    
    def __contains__(self, key: str) -> bool:
        return key in self._data
    
    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)
    
    def __repr__(self) -> str:
        return f"RunProxy({self._data})"
    
    def __iter__(self):
        return iter(self._data)
    
    def keys(self):
        return self._data.keys()
    
    def values(self):
        return self._data.values()
    
    def items(self):
        return self._data.items()


@dataclass
class WorkflowRun:
    """Workflow execution run record."""
    id: str
    workflow_name: str
    workflow_version: str = "1.0"
    status: str = "pending"
    trigger_type: str = "manual"
    trigger_data: str = ""
    created_at: datetime = None
    updated_at: datetime = None
    completed_at: datetime | None = None
    started_at: datetime | None = None
    error: str | None = None
    variables: str = "{}"  # JSON string
    current_step: str | None = None
    completed_steps: str = "[]"  # JSON string
    failed_steps: str = "[]"  # JSON string

    def __post_init__(self):
        if self.created_at is None:
            self.created_at = datetime.now()
        if self.updated_at is None:
            self.updated_at = datetime.now()


@dataclass
class StepExecution:
    """Step execution record."""
    id: str
    run_id: str
    step_id: str
    step_type: str
    status: str = "pending"
    input_data: str = "{}"  # JSON string
    output_data: str = "{}"  # JSON string
    error: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    retry_count: int = 0
    retry_after: float | None = None


@dataclass
class Checkpoint:
    """Workflow checkpoint for resume capability."""
    id: str
    run_id: str
    step_id: str
    variables: str  # JSON string
    completed_steps: str  # JSON string
    created_at: datetime = None


@dataclass
class WorkflowRunSummary:
    """Summary of workflow run for listing."""
    id: str
    workflow_name: str
    status: str
    trigger_type: str
    created_at: datetime
    completed_at: datetime | None


class WorkflowStateStore:
    """SQLite-backed workflow state persistence."""

    def __init__(self, db_path: Path, checkpoint_interval: int = 1):
        self.db_path = Path(db_path)
        self.checkpoint_interval = checkpoint_interval
        self._local = threading.local()
        self._init_db()

    def _get_connection(self):
        """Get a new database connection with WAL mode."""
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=30.0)
        conn.row_factory = sqlite3.Row
        # Enable WAL mode for better concurrency
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def _get_connection(self):
        """Get a database connection with WAL mode."""
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=30.0)
        conn.row_factory = sqlite3.Row
        # Enable WAL mode for better concurrency
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self):
        """Initialize database schema."""
        with self._get_connection() as conn:
            # Workflow runs table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS workflow_runs (
                    id TEXT PRIMARY KEY,
                    workflow_name TEXT NOT NULL DEFAULT 'default',
                    workflow_version TEXT DEFAULT '1.0',
                    status TEXT NOT NULL DEFAULT 'pending',
                    trigger_type TEXT DEFAULT 'manual',
                    trigger_data TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    completed_at TIMESTAMP,
                    started_at TIMESTAMP,
                    error TEXT,
                    variables TEXT DEFAULT '{}',
                    current_step TEXT,
                    completed_steps TEXT DEFAULT '[]',
                    failed_steps TEXT DEFAULT '[]'
                )
            """)
            
            # Step executions table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS step_executions (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES workflow_runs(id),
                    step_id TEXT NOT NULL,
                    step_type TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    input_data TEXT DEFAULT '{}',
                    output_data TEXT DEFAULT '{}',
                    error TEXT,
                    started_at TIMESTAMP,
                    completed_at TIMESTAMP,
                    retry_count INTEGER DEFAULT 0,
                    retry_after REAL
                )
            """)
            
            # Checkpoints table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS checkpoints (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES workflow_runs(id),
                    step_id TEXT NOT NULL,
                    variables TEXT NOT NULL,
                    completed_steps TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            
            # Create indexes
            conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_status ON workflow_runs(status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_workflow ON workflow_runs(workflow_name)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_steps_run ON step_executions(run_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_checkpoints_run ON checkpoints(run_id)")

    def create_run(self, workflow_name: str, inputs: dict = None) -> str:
        """Create a new workflow run."""
        run_id = f"run_{uuid4().hex[:12]}"
        
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO workflow_runs (id, workflow_name, variables, trigger_type, trigger_data)
                VALUES (?, ?, ?, ?, ?)
            """, (run_id, workflow_name, json.dumps(inputs or {}), "manual", "{}"))
        return run_id

    def get_run(self, run_id: str):
        """Get workflow run by ID."""
        with self._get_connection() as conn:
            row = conn.execute("SELECT * FROM workflow_runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                return None
            run = dict(row)
            # Parse JSON fields
            if run.get("variables"):
                run["variables"] = json.loads(run["variables"])
            else:
                run["variables"] = {}
            if run.get("completed_steps"):
                run["completed_steps"] = json.loads(run["completed_steps"])
            else:
                run["completed_steps"] = []
            if run.get("failed_steps"):
                run["failed_steps"] = json.loads(run["failed_steps"])
            else:
                run["failed_steps"] = []
            return _RunProxy(run)

    def update_run_status(self, run_id: str, status: str) -> None:
        """Update workflow run status."""
        with self._get_connection() as conn:
            now = datetime.now().isoformat()
            if status == "running":
                conn.execute(
                    "UPDATE workflow_runs SET status = ?, updated_at = ?, started_at = ? WHERE id = ?",
                    (status, datetime.now().isoformat(), datetime.now().isoformat(), run_id)
                )
            elif status in ("completed", "failed", "cancelled"):
                conn.execute(
                    "UPDATE workflow_runs SET status = ?, updated_at = ?, completed_at = ? WHERE id = ?",
                    (status, datetime.now().isoformat(), datetime.now().isoformat(), run_id)
                )
            else:
                conn.execute(
                    "UPDATE workflow_runs SET status = ?, updated_at = ? WHERE id = ?",
                    (status, datetime.now().isoformat(), run_id)
                )

    def update_variables(self, run_id: str, variables: dict) -> None:
        """Update workflow run variables (merge with existing)."""
        with self._get_connection() as conn:
            # Get current variables
            row = conn.execute("SELECT variables FROM workflow_runs WHERE id = ?", (run_id,)).fetchone()
            if row:
                current = json.loads(row["variables"]) if row["variables"] else {}
                current.update(variables)
                conn.execute(
                    "UPDATE workflow_runs SET variables = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(current), datetime.now().isoformat(), run_id)
                )

    def update_run_steps(self, run_id: str, completed_steps: list = None, failed_steps: list = None, current_step: str = None) -> None:
        """Update workflow run step progress."""
        with self._get_connection() as conn:
            updates = ["updated_at = ?"]
            params = [datetime.now().isoformat()]
            
            if completed_steps is not None:
                updates.append("completed_steps = ?")
                params.append(json.dumps(completed_steps))
            
            if failed_steps is not None:
                updates.append("failed_steps = ?")
                params.append(json.dumps(failed_steps))
            
            if current_step is not None:
                updates.append("current_step = ?")
                params.append(current_step)
            
            params.append(run_id)
            
            conn.execute(
                f"UPDATE workflow_runs SET {', '.join(updates)} WHERE id = ?",
                params
            )

    def get_run(self, run_id: str):
        """Get workflow run by ID."""
        with self._get_connection() as conn:
            row = conn.execute("SELECT * FROM workflow_runs WHERE id = ?", (run_id,)).fetchone()
            if row is None:
                return None
            run = dict(row)
            # Parse JSON fields
            if run.get("variables"):
                run["variables"] = json.loads(run["variables"])
            else:
                run["variables"] = {}
            if run.get("completed_steps"):
                run["completed_steps"] = json.loads(run["completed_steps"])
            else:
                run["completed_steps"] = []
            if run.get("failed_steps"):
                run["failed_steps"] = json.loads(run["failed_steps"])
            else:
                run["failed_steps"] = []
            return _RunProxy(run)

    def list_runs(self, workflow_name: str = None, status: str = None, limit: int = 100, offset: int = 0) -> list:
        """List workflow runs with optional filters."""
        query = "SELECT * FROM workflow_runs WHERE 1=1"
        params = []
        
        if workflow_name:
            query += " AND workflow_name = ?"
            params.append(workflow_name)
        
        if status:
            query += " AND status = ?"
            params.append(status)
        
        query += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        
        with self._get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(row) for row in rows]

    def delete_run(self, run_id: str) -> bool:
        """Delete a workflow run and all associated data."""
        with self._get_connection() as conn:
            conn.execute("DELETE FROM step_executions WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM checkpoints WHERE run_id = ?", (run_id,))
            cursor = conn.execute("DELETE FROM workflow_runs WHERE id = ?", (run_id,))
            return cursor.rowcount > 0

    def cleanup_old_runs(self, days: int = 30) -> int:
        """Delete runs older than specified days."""
        cutoff = datetime.now() - timedelta(days=days)
        cutoff_str = cutoff.isoformat()
        
        with self._get_connection() as conn:
            cursor = conn.execute(
                "DELETE FROM workflow_runs WHERE status IN ('completed', 'failed', 'cancelled') AND completed_at < ?",
                (cutoff.isoformat(),)
            )
            return cursor.rowcount

    # Step execution methods
    def save_step_execution(
        self,
        run_id: str,
        step_id: str,
        step_type: str,
        input_data: dict = None,
        output_data: dict = None,
        status: str = "pending",
        error: str = None,
        retry_count: int = 0,
    ) -> str:
        """Save step execution record."""
        execution_id = f"step_{uuid4().hex[:12]}"
        
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO step_executions 
                (id, run_id, step_id, step_type, status, input_data, output_data, error, started_at, retry_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                f"step_{uuid4().hex[:12]}",
                run_id, step_id, step_type, status,
                json.dumps(input_data) if input_data else "{}",
                json.dumps(output_data) if output_data else "{}",
                None,
                datetime.now().isoformat(),
                retry_count
            ))
        return f"step_{uuid4().hex[:12]}"

    def get_step_executions(self, run_id: str) -> list:
        """Get all step executions for a run."""
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM step_executions WHERE run_id = ? ORDER BY started_at",
                (run_id,)
            ).fetchall()
            return [_RunProxy(dict(row)) for row in rows]

    def get_step_execution(self, run_id: str, step_id: str):
        """Get specific step execution."""
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM step_executions WHERE run_id = ? AND step_id = ?",
                (run_id, step_id)
            ).fetchone()
            if row is None:
                return None
            return _RunProxy(dict(row))

    def update_step_retry(self, run_id: str, step_id: str, retry_count: int) -> None:
        """Update step retry count."""
        with self._get_connection() as conn:
            conn.execute(
                "UPDATE step_executions SET retry_count = ?, status = 'retrying' WHERE run_id = ? AND step_id = ?",
                (retry_count, run_id, step_id)
            )

    def get_step_execution(self, run_id: str, step_id: str):
        """Get specific step execution."""
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM step_executions WHERE run_id = ? AND step_id = ?",
                (run_id, step_id)
            ).fetchone()
            if row is None:
                return None
            return _RunProxy(dict(row))

    def get_step_executions(self, run_id: str) -> list:
        """Get all step executions for a run."""
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM step_executions WHERE run_id = ? ORDER BY started_at",
                (run_id,)
            ).fetchall()
            return [_RunProxy(dict(row)) for row in rows]

    def update_step_retry(self, run_id: str, step_id: str, retry_count: int) -> None:
        """Update step retry count."""
        with self._get_connection() as conn:
            conn.execute(
                "UPDATE step_executions SET retry_count = ?, status = 'retrying' WHERE run_id = ? AND step_id = ?",
                (retry_count, run_id, step_id)
            )

    def get_step_execution(self, run_id: str, step_id: str):
        """Get specific step execution."""
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM step_executions WHERE run_id = ? AND step_id = ?",
                (run_id, step_id)
            ).fetchone()
            if row is None:
                return None
            return _RunProxy(dict(row))

    def get_step_executions(self, run_id: str) -> list:
        """Get all step executions for a run."""
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM step_executions WHERE run_id = ? ORDER BY started_at",
                (run_id,)
            ).fetchall()
            return [_RunProxy(dict(row)) for row in rows]

    def update_step_retry(self, run_id: str, step_id: str, retry_count: int) -> None:
        """Update step retry count."""
        with self._get_connection() as conn:
            conn.execute(
                "UPDATE step_executions SET retry_count = ?, status = 'retrying' WHERE run_id = ? AND step_id = ?",
                (retry_count, run_id, step_id)
            )

    # Checkpoint methods
    def save_checkpoint(
        self,
        run_id: str,
        step_id: str,
        variables: dict,
        completed_steps: list[str],
    ) -> str:
        """Save checkpoint for resume capability."""
        checkpoint_id = f"chk_{uuid4().hex[:12]}"
        
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO checkpoints (id, run_id, step_id, variables, completed_steps)
                VALUES (?, ?, ?, ?, ?)
            """, (
                f"chk_{uuid4().hex[:12]}",
                run_id, step_id,
                json.dumps(variables),
                json.dumps(completed_steps),
            ))
        return f"chk_{uuid4().hex[:12]}"

    def get_latest_checkpoint(self, run_id: str):
        """Get the latest checkpoint for a run."""
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM checkpoints WHERE run_id = ? ORDER BY created_at DESC LIMIT 1",
                (run_id,)
            ).fetchone()
            if row is None:
                return None
            checkpoint = dict(row)
            # Parse JSON fields
            if checkpoint.get("variables"):
                checkpoint["variables"] = json.loads(checkpoint["variables"])
            else:
                checkpoint["variables"] = {}
            if checkpoint.get("completed_steps"):
                checkpoint["completed_steps"] = json.loads(checkpoint["completed_steps"])
            else:
                checkpoint["completed_steps"] = []
            return _RunProxy(checkpoint)

    def get_checkpoints(self, run_id: str) -> list:
        """Get all checkpoints for a run."""
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM checkpoints WHERE run_id = ? ORDER BY created_at",
                (run_id,)
            ).fetchall()
            return [_RunProxy(dict(row)) for row in rows]

    def resume_from_checkpoint(self, run_id: str):
        """Resume workflow from latest checkpoint."""
        checkpoint = self.get_latest_checkpoint(run_id)
        if not checkpoint:
            return None
        
        # Checkpoint variables are already parsed by get_latest_checkpoint
        variables = checkpoint.variables if isinstance(checkpoint.variables, dict) else json.loads(checkpoint.variables)
        completed_steps = checkpoint.completed_steps if isinstance(checkpoint.completed_steps, list) else json.loads(checkpoint.completed_steps)
        
        with self._get_connection() as conn:
            conn.execute("""
                UPDATE workflow_runs 
                SET variables = ?, current_step = ?, completed_steps = ?, status = 'running', updated_at = ?
                WHERE id = ?
            """, (
                json.dumps(variables),
                f"step{len(completed_steps) + 1}",
                json.dumps(completed_steps),
                datetime.now().isoformat(),
                run_id
            ))
        
        run = self.get_run(run_id)
        return run

    def get_checkpoints(self, run_id: str) -> list:
        """Get all checkpoints for a run."""
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM checkpoints WHERE run_id = ? ORDER BY created_at",
                (run_id,)
            ).fetchall()
            return [_RunProxy(dict(row)) for row in rows]

    def resume_from_checkpoint(self, run_id: str):
        """Resume workflow from latest checkpoint."""
        checkpoint = self.get_latest_checkpoint(run_id)
        if not checkpoint:
            return None
        
        # Checkpoint variables are already parsed by get_latest_checkpoint
        variables = checkpoint.variables if isinstance(checkpoint.variables, dict) else json.loads(checkpoint.variables)
        completed_steps = checkpoint.completed_steps if isinstance(checkpoint.completed_steps, list) else json.loads(checkpoint.completed_steps)
        
        with self._get_connection() as conn:
            conn.execute("""
                UPDATE workflow_runs 
                SET variables = ?, current_step = ?, completed_steps = ?, status = 'running', updated_at = ?
                WHERE id = ?
            """, (
                json.dumps(variables),
                f"step{len(completed_steps) + 1}",
                json.dumps(completed_steps),
                datetime.now().isoformat(),
                run_id
            ))
        
        run = self.get_run(run_id)
        return run

    def get_checkpoints(self, run_id: str) -> list:
        """Get all checkpoints for a run."""
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM checkpoints WHERE run_id = ? ORDER BY created_at",
                (run_id,)
            ).fetchall()
            return [_RunProxy(dict(row)) for row in rows]

    def list_runs(self, workflow_name: str = None, status: str = None, limit: int = 100, offset: int = 0) -> list:
        """List workflow runs with optional filters."""
        query = "SELECT * FROM workflow_runs WHERE 1=1"
        params = []
        
        if workflow_name:
            query += " AND workflow_name = ?"
            params.append(workflow_name)
        
        if status:
            query += " AND status = ?"
            params.append(status)
        
        query += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        
        with self._get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(row) for row in rows]

    def delete_run(self, run_id: str) -> bool:
        """Delete a workflow run and all associated data."""
        with self._get_connection() as conn:
            conn.execute("DELETE FROM step_executions WHERE run_id = ?", (run_id,))
            conn.execute("DELETE FROM checkpoints WHERE run_id = ?", (run_id,))
            cursor = conn.execute("DELETE FROM workflow_runs WHERE id = ?", (run_id,))
            return cursor.rowcount > 0

    def cleanup_old_runs(self, days: int = 30) -> int:
        """Delete runs older than specified days."""
        cutoff = datetime.now() - timedelta(days=days)
        cutoff_str = cutoff.isoformat()
        
        with self._get_connection() as conn:
            cursor = conn.execute(
                "DELETE FROM workflow_runs WHERE status IN ('completed', 'failed', 'cancelled') AND completed_at < ?",
                (cutoff_str,)
            )
            return cursor.rowcount

    def close(self):
        """Close any open connections (no-op since we use per-operation connections)."""
        pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        pass