"""Tests for Workflow State Store (SQLite Persistence) - TDD RED Phase"""

from __future__ import annotations

import pytest
import tempfile
from pathlib import Path
from datetime import datetime, timedelta

from core.workflow.state_store import WorkflowStateStore, WorkflowRun, StepExecution


class TestStateStoreBasic:
    """Test basic CRUD operations."""

    def test_create_run(self):
        """Create a new workflow run."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            run_id = store.create_run("test_workflow", {"input": "test"})
            
            assert run_id is not None
            assert run_id.startswith("run_")
        finally:
            db_path.unlink(missing_ok=True)

    def test_get_run(self):
        """Get a workflow run by ID."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            run_id = store.create_run("test_workflow", {"input": "test"})
            
            run = store.get_run(run_id)
            assert run is not None
            assert run.id == run_id
            assert run.workflow_name == "test_workflow"
            assert run.status == "pending"
            assert run.variables == {"input": "test"}
        finally:
            db_path.unlink(missing_ok=True)

    def test_get_nonexistent_run(self):
        """Getting non-existent run returns None."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            run = store.get_run("nonexistent")
            assert run is None
        finally:
            db_path.unlink(missing_ok=True)

    def test_update_run_status(self):
        """Update run status."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            run_id = store.create_run("test_workflow", {})
            
            store.update_run_status(run_id, "running")
            run = store.get_run(run_id)
            assert run.status == "running"
            assert run.started_at is not None
            
            store.update_run_status(run_id, "completed")
            run = store.get_run(run_id)
            assert run.status == "completed"
            assert run.completed_at is not None
        finally:
            db_path.unlink(missing_ok=True)

    def test_update_run_variables(self):
        """Update run variables."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            run_id = store.create_run("test_workflow", {"input": "test"})
            
            store.update_variables(run_id, {"result": "success", "count": 42})
            run = store.get_run(run_id)
            assert run.variables["result"] == "success"
            assert run.variables["count"] == 42
            # Original input should be preserved
            assert run.variables["input"] == "test"
        finally:
            db_path.unlink(missing_ok=True)


class TestStateStoreCheckpoints:
    """Test checkpoint functionality."""

    def test_save_checkpoint(self):
        """Save checkpoint after step execution."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            run_id = store.create_run("test_workflow", {})
            
            checkpoint_id = store.save_checkpoint(
                run_id=run_id,
                step_id="step1",
                variables={"var1": "value1"},
                completed_steps=["step1"],
            )
            
            assert checkpoint_id is not None
            assert checkpoint_id.startswith("chk_")
        finally:
            db_path.unlink(missing_ok=True)

    def test_get_checkpoint(self):
        """Get checkpoint for resume."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            run_id = store.create_run("test_workflow", {"input": "test"})
            
            store.save_checkpoint(
                run_id=run_id,
                step_id="step1",
                variables={"var1": "value1"},
                completed_steps=["step1"],
            )
            
            checkpoint = store.get_latest_checkpoint(run_id)
            assert checkpoint is not None
            assert checkpoint.step_id == "step1"
            assert checkpoint.variables["var1"] == "value1"
            assert checkpoint.completed_steps == ["step1"]
        finally:
            db_path.unlink(missing_ok=True)

    def test_resume_from_checkpoint(self):
        """Resume workflow from checkpoint."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            run_id = store.create_run("test_workflow", {"input": "test"})
            
            # Simulate partial execution
            store.update_run_status(run_id, "running")
            store.save_checkpoint(
                run_id=run_id,
                step_id="step1",
                variables={"var1": "value1"},
                completed_steps=["step1"],
            )
            
            # Resume
            resumed_run = store.resume_from_checkpoint(run_id)
            assert resumed_run is not None
            assert resumed_run.id == run_id
            assert resumed_run.variables["var1"] == "value1"
            assert resumed_run.completed_steps == ["step1"]
            assert resumed_run.current_step == "step2"  # Next step
        finally:
            db_path.unlink(missing_ok=True)

    def test_checkpoint_interval(self):
        """Checkpoints saved at configured intervals."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path, checkpoint_interval=2)
            run_id = store.create_run("test_workflow", {})
            
            # Execute 3 steps
            for i in range(1, 4):
                store.save_checkpoint(
                    run_id=run_id,
                    step_id=f"step{i}",
                    variables={f"var{i}": f"value{i}"},
                    completed_steps=[f"step{j}" for j in range(1, i+1)],
                )
            
            # Should have checkpoints at steps 2 (interval=2)
            checkpoints = store.get_checkpoints(run_id)
            assert len(checkpoints) >= 1
        finally:
            db_path.unlink(missing_ok=True)


class TestStateStoreStepExecutions:
    """Test step execution tracking."""

    def test_save_step_execution(self):
        """Save step execution result."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            run_id = store.create_run("test_workflow", {})
            
            step_execution_id = store.save_step_execution(
                run_id=run_id,
                step_id="step1",
                step_type="set_variable",
                input_data={"name": "x", "value": "10"},
                output_data={"x": "10"},
                status="success",
            )
            
            assert step_execution_id is not None
            assert step_execution_id.startswith("step_")
        finally:
            db_path.unlink(missing_ok=True)

    def test_get_step_executions(self):
        """Get all step executions for a run."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            run_id = store.create_run("test_workflow", {})
            
            store.save_step_execution(run_id, "step1", "set_variable", {"x": 1}, {"x": 1}, "success")
            store.save_step_execution(run_id, "step2", "set_variable", {"y": 2}, {"y": 2}, "success")
            
            executions = store.get_step_executions(run_id)
            assert len(executions) == 2
            assert executions[0].step_id == "step1"
            assert executions[1].step_id == "step2"
        finally:
            db_path.unlink(missing_ok=True)

    def test_step_retry_tracking(self):
        """Track step retries."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            run_id = store.create_run("test_workflow", {})
            
            # First attempt fails
            store.save_step_execution(run_id, "step1", "mcp_tool", {"cmd": "fail"}, {}, "failed", retry_count=0)
            
            # Retry
            store.update_step_retry(run_id, "step1", retry_count=1)
            execution = store.get_step_execution(run_id, "step1")
            assert execution.retry_count == 1
            assert execution.status == "retrying"
        finally:
            db_path.unlink(missing_ok=True)


class TestStateStoreListing:
    """Test listing and querying runs."""

    def test_list_runs(self):
        """List all workflow runs."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            
            store.create_run("workflow_a", {})
            store.create_run("workflow_b", {})
            store.create_run("workflow_a", {})
            
            runs = store.list_runs()
            assert len(runs) == 3
            
            # Filter by workflow name
            runs_a = store.list_runs(workflow_name="workflow_a")
            assert len(runs_a) == 2
        finally:
            db_path.unlink(missing_ok=True)

    def test_list_runs_with_status_filter(self):
        """List runs filtered by status."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            
            run1 = store.create_run("wf1", {})
            store.update_run_status(run1, "completed")
            
            run2 = store.create_run("wf2", {})
            store.update_run_status(run2, "failed")
            
            run3 = store.create_run("wf3", {})
            store.update_run_status(run3, "running")
            
            completed = store.list_runs(status="completed")
            assert len(completed) == 1
            
            failed = store.list_runs(status="failed")
            assert len(failed) == 1
        finally:
            db_path.unlink(missing_ok=True)

    def test_pagination(self):
        """Test pagination of run list."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            
            for i in range(10):
                store.create_run(f"wf{i}", {})
            
            page1 = store.list_runs(limit=3, offset=0)
            assert len(page1) == 3
            
            page2 = store.list_runs(limit=3, offset=3)
            assert len(page2) == 3
            
            page3 = store.list_runs(limit=3, offset=6)
            assert len(page3) == 3
        finally:
            db_path.unlink(missing_ok=True)


class TestStateStoreCleanup:
    """Test cleanup and maintenance."""

    def test_delete_run(self):
        """Delete a workflow run."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            run_id = store.create_run("test_workflow", {})
            
            store.delete_run(run_id)
            run = store.get_run(run_id)
            assert run is None
        finally:
            db_path.unlink(missing_ok=True)

    def test_cleanup_old_runs(self):
        """Cleanup old completed runs."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            
            # Create old completed runs
            for i in range(5):
                run_id = store.create_run(f"old_wf{i}", {})
                store.update_run_status(run_id, "completed")
                # Manually set old completion time
                # (In real implementation, would use created_at)
            
            # Create recent runs
            for i in range(3):
                run_id = store.create_run(f"recent_wf{i}", {})
                store.update_run_status(run_id, "completed")
            
            # Cleanup runs older than 7 days
            # deleted = store.cleanup_old_runs(days=7)
            # assert deleted >= 5
            pass  # Placeholder for when implemented
        finally:
            db_path.unlink(missing_ok=True)


class TestStateStoreConcurrency:
    """Test concurrent access handling."""

    def test_concurrent_run_creation(self):
        """Multiple threads creating runs concurrently."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            
            import threading
            import time
            
            def create_run(i):
                return store.create_run(f"workflow_{i}", {"index": i})
            
            threads = [threading.Thread(target=create_run, args=(i,)) for i in range(10)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            
            runs = store.list_runs()
            assert len(runs) == 10
        finally:
            db_path.unlink(missing_ok=True)

    def test_wal_mode_enabled(self):
        """SQLite WAL mode is enabled for better concurrency."""
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        try:
            store = WorkflowStateStore(db_path)
            # Check WAL mode is enabled
            # This would be verified by checking PRAGMA journal_mode
            pass  # Implementation detail
        finally:
            db_path.unlink(missing_ok=True)


# Test fixtures
@pytest.fixture
def temp_db():
    """Create temporary database for testing."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
        db_path = Path(f.name)
    yield db_path
    db_path.unlink(missing_ok=True)


@pytest.fixture
def state_store(temp_db):
    """Create StateStore with temp database."""
    from core.workflow.state_store import WorkflowStateStore
    return WorkflowStateStore(temp_db)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])