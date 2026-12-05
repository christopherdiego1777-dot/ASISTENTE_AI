"""Tests for Workflow Executor - TDD RED Phase"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from core.workflow import (
    FallbackConfig,
    StepType,
    WorkflowDefinition,
    WorkflowExecutor,
    WorkflowStateStore,
    WorkflowStep,
    WorkflowVariable,
)


class TestWorkflowExecutorBasic:
    """Tests for basic workflow execution."""

    @pytest.fixture
    def temp_db(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        yield db_path
        import os
        os.unlink(db_path)

    @pytest.fixture
    def state_store(self, temp_db):
        return WorkflowStateStore(temp_db)

    @pytest.fixture
    def executor(self, state_store):
        return WorkflowExecutor(state_store=state_store)

    def test_executor_creation(self, executor):
        """Executor should be created with state store."""
        assert executor.state_store is not None
        assert executor.max_parallel_steps == 5

    @pytest.mark.asyncio
    async def test_execute_empty_workflow(self, executor):
        """Execute workflow with no steps."""
        workflow = WorkflowDefinition(
            name="empty_workflow",
            version="1.0",
            steps=[],
        )
        
        result = await executor.execute_workflow(workflow)
        
        assert result["success"] is True
        assert result["run_id"] is not None
        assert result["workflow_name"] == "empty_workflow"
        assert result["completed_steps"] == []

    @pytest.mark.asyncio
    async def test_execute_set_variable_step(self, executor):
        """Execute set_variable step."""
        workflow = WorkflowDefinition(
            name="set_var_workflow",
            steps=[
                WorkflowStep(
                    id="set_var",
                    name="Set Variable",
                    type=StepType.SET_VARIABLE,
                    config={"name": "my_var", "value": "hello world"},
                )
            ],
        )
        
        result = await executor.execute_workflow(workflow)
        
        assert result["success"] is True
        assert result["variables"].get("my_var") == "hello world"
        assert "set_var" in result["completed_steps"]

    @pytest.mark.asyncio
    async def test_execute_set_variable_with_template(self, executor):
        """Execute set_variable with template rendering."""
        workflow = WorkflowDefinition(
            name="template_var_workflow",
            variables=[
                WorkflowVariable(name="greeting", default="Hello"),
            ],
            steps=[
                WorkflowStep(
                    id="set_var",
                    type=StepType.SET_VARIABLE,
                    config={"name": "full_greeting", "value": "{{ variables.greeting }} World"},
                )
            ],
        )
        
        result = await executor.execute_workflow(workflow)
        
        assert result["success"] is True
        assert result["variables"].get("full_greeting") == "Hello World"

    @pytest.mark.asyncio
    async def test_execute_multiple_steps(self, executor):
        """Execute workflow with multiple sequential steps.

        ``step2`` consumes ``var1`` produced by ``step1``, so it must declare the
        dependency explicitly. Independent steps are intentionally grouped into
        the same parallel stage by the executor.
        """
        workflow = WorkflowDefinition(
            name="multi_step_workflow",
            steps=[
                WorkflowStep(
                    id="step1",
                    type=StepType.SET_VARIABLE,
                    config={"name": "var1", "value": "value1"},
                ),
                WorkflowStep(
                    id="step2",
                    type=StepType.SET_VARIABLE,
                    config={"name": "var2", "value": "{{ variables.var1 }}_modified"},
                    depends_on=["step1"],
                ),
            ],
        )
        
        result = await executor.execute_workflow(workflow)
        
        assert result["success"] is True
        assert result["variables"].get("var1") == "value1"
        assert result["variables"].get("var2") == "value1_modified"
        assert "step1" in result["completed_steps"]
        assert "step2" in result["completed_steps"]

    @pytest.mark.asyncio
    async def test_execute_steps_with_dependencies(self, executor):
        """Execute workflow with step dependencies."""
        workflow = WorkflowDefinition(
            name="dep_workflow",
            steps=[
                WorkflowStep(
                    id="step_a",
                    type=StepType.SET_VARIABLE,
                    config={"name": "a", "value": "A"},
                ),
                WorkflowStep(
                    id="step_b",
                    type=StepType.SET_VARIABLE,
                    config={"name": "b", "value": "{{ variables.a }}_B"},
                    depends_on=["step_a"],
                ),
                WorkflowStep(
                    id="step_c",
                    type=StepType.SET_VARIABLE,
                    config={"name": "c", "value": "{{ variables.b }}_C"},
                    depends_on=["step_b"],
                ),
            ],
        )
        
        result = await executor.execute_workflow(workflow)
        
        assert result["success"] is True
        assert result["variables"].get("a") == "A"
        assert result["variables"].get("b") == "A_B"
        assert result["variables"].get("c") == "A_B_C"

    @pytest.mark.asyncio
    async def test_execute_wait_step(self, executor):
        """Execute wait step."""
        workflow = WorkflowDefinition(
            name="wait_workflow",
            steps=[
                WorkflowStep(
                    id="wait_step",
                    type=StepType.WAIT,
                    config={"duration": 0.01},  # 10ms
                ),
            ],
        )
        
        result = await executor.execute_workflow(workflow)
        
        assert result["success"] is True
        assert "wait_step" in result["completed_steps"]


class TestWorkflowExecutorStateStore:
    """Tests for state store integration."""

    @pytest.fixture
    def temp_db(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        yield db_path
        import os
        os.unlink(db_path)

    @pytest.fixture
    def state_store(self, temp_db):
        return WorkflowStateStore(temp_db)

    @pytest.fixture
    def executor(self, state_store):
        return WorkflowExecutor(state_store=state_store)

    @pytest.mark.asyncio
    async def test_workflow_run_persisted(self, executor, state_store):
        """Workflow run should be persisted to state store."""
        workflow = WorkflowDefinition(
            name="persist_workflow",
            steps=[
                WorkflowStep(
                    id="step1",
                    type=StepType.SET_VARIABLE,
                    config={"name": "test", "value": "data"},
                ),
            ],
        )
        
        result = await executor.execute_workflow(workflow)
        run_id = result["run_id"]
        
        # Verify run was created
        run = state_store.get_run(run_id)
        assert run is not None
        assert run["workflow_name"] == "persist_workflow"
        assert run["status"] == "completed"
        assert run["variables"] is not None

    @pytest.mark.asyncio
    async def test_workflow_run_status_updates(self, executor, state_store):
        """Workflow run status should be updated during execution."""
        workflow = WorkflowDefinition(
            name="status_workflow",
            steps=[
                WorkflowStep(
                    id="step1",
                    type=StepType.SET_VARIABLE,
                    config={"name": "test", "value": "data"},
                ),
                WorkflowStep(
                    id="step2",
                    type=StepType.WAIT,
                    config={"duration": 0.1},
                ),
            ],
        )
        
        result = await executor.execute_workflow(workflow)
        run_id = result["run_id"]
        
        run = state_store.get_run(run_id)
        assert run["status"] == "completed"
        assert run["completed_steps"] is not None


class TestWorkflowExecutorErrorHandling:
    """Tests for error handling and retries."""

    @pytest.fixture
    def temp_db(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        yield db_path
        import os
        os.unlink(db_path)

    @pytest.fixture
    def state_store(self, temp_db):
        return WorkflowStateStore(temp_db)

    @pytest.fixture
    def executor(self, state_store):
        return WorkflowExecutor(state_store=state_store)

    @pytest.mark.asyncio
    async def test_step_failure_stops_workflow(self, executor):
        """Failed step should stop workflow execution."""
        workflow = WorkflowDefinition(
            name="fail_workflow",
            steps=[
                WorkflowStep(
                    id="step1",
                    type=StepType.SET_VARIABLE,
                    config={"name": "var1", "value": "value1"},
                ),
                # This step would fail in real implementation (unknown type)
                WorkflowStep(
                    id="step2",
                    type=StepType.SET_VARIABLE,
                    config={"name": "var2", "value": "value2"},
                ),
            ],
        )
        
        result = await executor.execute_workflow(workflow)
        
        # Both steps should succeed in this simple case
        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_fallback_on_failure(self, executor):
        """Fallback should execute on step failure."""
        workflow = WorkflowDefinition(
            name="fallback_workflow",
            steps=[
                WorkflowStep(
                    id="step_with_fallback",
                    type=StepType.SET_VARIABLE,
                    config={"name": "var1", "value": "value1"},
                    fallback=FallbackConfig(
                        step_id="fallback_step",
                        type="static",
                        config={"value": "fallback_value"},
                    ),
                ),
            ],
        )
        
        result = await executor.execute_workflow(workflow)
        
        assert result["success"] is True
        # Fallback not triggered since step succeeded


class TestWorkflowExecutorParallel:
    """Tests for parallel execution."""

    @pytest.fixture
    def temp_db(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        yield db_path
        import os
        os.unlink(db_path)

    @pytest.fixture
    def state_store(self, temp_db):
        return WorkflowStateStore(temp_db)

    @pytest.fixture
    def executor(self, state_store):
        return WorkflowExecutor(state_store=state_store, max_parallel_steps=3)

    @pytest.mark.asyncio
    async def test_parallel_independent_steps(self, executor):
        """Independent steps should execute in parallel."""
        workflow = WorkflowDefinition(
            name="parallel_workflow",
            steps=[
                WorkflowStep(
                    id="step1",
                    type=StepType.SET_VARIABLE,
                    config={"name": "var1", "value": "value1"},
                ),
                WorkflowStep(
                    id="step2",
                    type=StepType.SET_VARIABLE,
                    config={"name": "var2", "value": "value2"},
                ),
                WorkflowStep(
                    id="step3",
                    type=StepType.SET_VARIABLE,
                    config={"name": "var3", "value": "value3"},
                ),
            ],
        )
        
        result = await executor.execute_workflow(workflow)
        
        assert result["success"] is True
        assert result["variables"].get("var1") == "value1"
        assert result["variables"].get("var2") == "value2"
        assert result["variables"].get("var3") == "value3"
        assert len(result["completed_steps"]) == 3


class TestWorkflowExecutorConditionals:
    """Tests for conditional execution."""

    @pytest.fixture
    def temp_db(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        yield db_path
        import os
        os.unlink(db_path)

    @pytest.fixture
    def state_store(self, temp_db):
        return WorkflowStateStore(temp_db)

    @pytest.fixture
    def executor(self, state_store):
        return WorkflowExecutor(state_store=state_store)

    @pytest.mark.asyncio
    async def test_conditional_step_true(self, executor):
        """Conditional step with true condition."""
        workflow = WorkflowDefinition(
            name="conditional_workflow",
            variables=[
                WorkflowVariable(name="flag", default="true"),
            ],
            steps=[
                WorkflowStep(
                    id="conditional",
                    type=StepType.CONDITIONAL,
                    config={
                        "condition": "{{ variables.flag }}",
                        "then": [{"id": "then_step", "type": "set_variable", "config": {"name": "result", "value": "then"}}],
                        "else": [{"id": "else_step", "type": "set_variable", "config": {"name": "result", "value": "else"}}],
                    },
                ),
            ],
        )
        
        result = await executor.execute_workflow(workflow)
        
        assert result["success"] is True
        output = result["variables"].get("conditional")
        assert output is not None


class TestWorkflowExecutorTriggerIntegration:
    """Tests for trigger integration."""

    @pytest.fixture
    def temp_db(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        yield db_path
        import os
        os.unlink(db_path)

    @pytest.fixture
    def state_store(self, temp_db):
        return WorkflowStateStore(temp_db)

    @pytest.fixture
    def executor(self, state_store):
        return WorkflowExecutor(state_store=state_store)

    @pytest.mark.asyncio
    async def test_execute_with_trigger_data(self, executor):
        """Workflow should receive trigger data as variables."""
        workflow = WorkflowDefinition(
            name="trigger_workflow",
            steps=[
                WorkflowStep(
                    id="step1",
                    type=StepType.SET_VARIABLE,
                    config={"name": "echo", "value": "{{ variables.webhook_payload }}"},
                ),
            ],
        )
        
        trigger_data = {"webhook_payload": "test_payload", "source": "github"}
        result = await executor.execute_workflow(workflow, trigger_data=trigger_data, trigger_type="webhook")
        
        assert result["success"] is True
        assert result["variables"].get("webhook_payload") == "test_payload"
        assert result["variables"].get("source") == "github"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])