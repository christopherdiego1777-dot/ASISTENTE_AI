"""Tests for Workflow DSL Schema - TDD RED Phase"""

from __future__ import annotations

from typing import Any
import pytest
from pydantic import ValidationError

# These imports will fail initially (RED phase)
from core.workflow.schema import (
    WorkflowDefinition,
    WorkflowTrigger,
    WorkflowVariable,
    WorkflowStep,
    StepType,
    TriggerType,
    RetryPolicy,
    FallbackConfig,
    CompensationConfig,
    WorkflowRun,
    StepExecution,
    WorkflowResult,
    StepResult,
)
from core.workflow.parser import WorkflowParser

# Minimal valid workflow YAML
MINIMAL_WORKFLOW_YAML = """
version: "1.0"
name: "test_workflow"
steps:
  - id: step1
    type: "set_variable"
    config:
      name: "greeting"
      value: "hello"
"""

# Workflow with variables
WORKFLOW_WITH_VARIABLES_YAML = """
version: "1.0"
name: "workflow_with_vars"
variables:
  - name: "environment"
    type: "string"
    default: "production"
  - name: "api_key"
    type: "string"
    secret: true
    description: "API key for external service"
steps:
  - id: step1
    type: "set_variable"
    config:
      name: "message"
      value: "Hello {{ variables.environment }}"
"""

# Workflow with triggers
WORKFLOW_WITH_TRIGGERS_YAML = """
version: "1.0"
name: "workflow_with_triggers"
triggers:
  - type: "cron"
    config:
      expression: "0 2 * * *"
      timezone: "UTC"
  - type: "file_watch"
    config:
      paths: ["/tmp/watch"]
      events: ["modified", "created"]
steps:
  - id: step1
    type: "set_variable"
    config:
      name: "triggered"
      value: "true"
"""

# Workflow with steps
WORKFLOW_WITH_STEPS_YAML = """
version: "1.0"
name: "workflow_with_steps"
steps:
  - id: step1
    name: "First step"
    type: "set_variable"
    config:
      name: "x"
      value: "10"
  - id: step2
    name: "Second step"
    type: "set_variable"
    depends_on: ["step1"]
    config:
      name: "y"
      value: "{{ steps.step1.output }}"
"""

# Workflow with all trigger types
WORKFLOW_ALL_TRIGGERS_YAML = """
version: "1.0"
name: "all_triggers"
triggers:
  - type: "cron"
    config:
      expression: "0 * * * *"
      timezone: "America/New_York"
  - type: "file_watch"
    config:
      paths: ["/tmp/input", "/data/watch"]
      events: ["created", "modified", "deleted"]
  - type: "webhook"
    config:
      path: "/webhook/trigger"
      secret: "secret123"
  - type: "manual"
steps:
  - id: step1
    type: "set_variable"
    config:
      name: "test"
      value: "triggered"
"""

# Workflow with error handling
WORKFLOW_ERROR_HANDLING_YAML = """
version: "1.0"
name: "error_handling"
steps:
  - id: flaky_step
    type: "mcp_tool"
    config:
      tool: "shell"
      args:
        command: "exit 1"
    retry:
      max_attempts: 3
      base_delay_seconds: 1.0
      max_delay_seconds: 30.0
      exponential_base: 2.0
    fallback:
      step_id: "fallback_step"
      condition: "on_failure"
  - id: fallback_step
    type: "set_variable"
    config:
      name: "error_handled"
      value: "fallback executed"
  - id: compensated_step
    type: "set_variable"
    config:
      name: "value"
      value: "done"
    compensation:
      step_id: "cleanup"
      condition: "on_workflow_failure"
  - id: cleanup
    type: "set_variable"
    config:
      name: "cleaned_up"
      value: "true"
"""

# Invalid workflow - circular dependency
INVALID_CIRCULAR_YAML = """
version: "1.0"
name: "circular"
steps:
  - id: step1
    type: "set_variable"
    depends_on: ["step2"]
    config:
      name: "a"
      value: "1"
  - id: step2
    type: "set_variable"
    depends_on: ["step1"]
    config:
      name: "b"
      value: "2"
"""

# Invalid workflow - unknown step type
INVALID_UNKNOWN_STEP_YAML = """
version: "1.0"
name: "unknown_step"
steps:
  - id: step1
    type: "unknown_type"
    config:
      name: "x"
      value: "1"
"""

# Invalid workflow - missing depends_on
INVALID_MISSING_DEP_YAML = """
version: "1.0"
name: "missing_dep"
steps:
  - id: step1
    type: "set_variable"
    depends_on: ["nonexistent"]
    config:
      name: "x"
      value: "1"
"""

# Invalid workflow - missing required field
INVALID_MISSING_FIELD_YAML = """
version: "1.0"
name: "missing_field"
steps:
  - id: step1
    type: "set_variable"
    config:
      value: "1"
"""


class TestWorkflowSchemaMinimal:
    """Test minimal valid workflow schema."""

    def test_minimal_workflow_parses(self):
        """Minimal valid workflow should parse without error."""
        workflow = WorkflowParser().parse_string(MINIMAL_WORKFLOW_YAML)
        assert workflow.name == "test_workflow"
        assert len(workflow.steps) == 1
        assert workflow.steps[0].id == "step1"
        assert workflow.steps[0].type == StepType.SET_VARIABLE


class TestWorkflowSchemaVariables:
    """Test workflow variables schema."""

    def test_workflow_with_variables(self):
        """Workflow with variables should parse correctly."""
        workflow = WorkflowParser().parse_string(WORKFLOW_WITH_VARIABLES_YAML)
        assert workflow.name == "workflow_with_vars"
        assert len(workflow.variables) == 2
        assert workflow.variables[0].name == "environment"
        assert workflow.variables[0].default == "production"
        assert workflow.variables[1].name == "api_key"
        assert workflow.variables[1].secret is True

    def test_variable_defaults(self):
        """Variable defaults should be preserved."""
        workflow = WorkflowParser().parse_string(WORKFLOW_WITH_VARIABLES_YAML)
        assert workflow.variables[0].default == "production"
        assert workflow.variables[1].default is None

    def test_variable_secret_flag(self):
        """Secret flag should be preserved."""
        workflow = WorkflowParser().parse_string(WORKFLOW_WITH_VARIABLES_YAML)
        assert workflow.variables[1].secret is True


class TestWorkflowSchemaTriggers:
    """Test workflow triggers schema."""

    def test_workflow_with_cron_trigger(self):
        """Cron trigger should parse correctly."""
        workflow = WorkflowParser().parse_string(WORKFLOW_WITH_TRIGGERS_YAML)
        assert len(workflow.triggers) == 2
        assert workflow.triggers[0].type == TriggerType.CRON
        assert workflow.triggers[0].config.expression == "0 2 * * *"
        assert workflow.triggers[0].config.timezone == "UTC"

    def test_workflow_with_file_watch_trigger(self):
        """File watch trigger should parse correctly."""
        workflow = WorkflowParser().parse_string(WORKFLOW_WITH_TRIGGERS_YAML)
        assert workflow.triggers[1].type == TriggerType.FILE_WATCH
        assert workflow.triggers[1].config.paths == ["/tmp/watch"]
        assert workflow.triggers[1].config.events == ["modified", "created"]

    def test_workflow_with_all_trigger_types(self):
        """All trigger types should be supported."""
        from core.workflow.schema import TriggerType
        workflow = WorkflowParser().parse_string("""
version: "1.0"
name: "all_triggers"
triggers:
  - type: "cron"
    config:
      expression: "0 * * * *"
      timezone: "America/New_York"
  - type: "file_watch"
    config:
      paths: ["/tmp/input", "/data/watch"]
      events: ["created", "modified", "deleted"]
  - type: "webhook"
    config:
      path: "/webhook/trigger"
      secret: "secret123"
  - type: "manual"
steps:
  - id: step1
    type: "set_variable"
    config:
      name: "test"
      value: "triggered"
""")
        assert len(workflow.triggers) == 4
        trigger_types = {t.type for t in workflow.triggers}
        assert trigger_types == {TriggerType.CRON, TriggerType.FILE_WATCH, TriggerType.WEBHOOK, TriggerType.MANUAL}


class TestWorkflowSchemaSteps:
    """Test workflow steps schema."""

    def test_workflow_with_steps(self):
        """Steps with dependencies should parse correctly."""
        workflow = WorkflowParser().parse_string("""
version: "1.0"
name: "workflow_with_steps"
steps:
  - id: step1
    name: "First step"
    type: "set_variable"
    config:
      name: "x"
      value: "10"
  - id: step2
    name: "Second step"
    type: "set_variable"
    depends_on: ["step1"]
    config:
      name: "y"
      value: "{{ steps.step1.output }}"
""")
        assert len(workflow.steps) == 2
        assert workflow.steps[0].id == "step1"
        assert workflow.steps[1].id == "step2"
        assert workflow.steps[1].depends_on == ["step1"]

    def test_step_dependencies(self):
        """Step dependencies should be preserved."""
        workflow = WorkflowParser().parse_string("""
version: "1.0"
name: "test"
steps:
  - id: step1
    type: "set_variable"
    config:
      name: "x"
      value: "1"
  - id: step2
    type: "set_variable"
    depends_on: ["step1"]
    config:
      name: "y"
      value: "2"
""")
        assert workflow.steps[1].depends_on == ["step1"]

    def test_step_config_preserved(self):
        """Step config should be preserved."""
        workflow = WorkflowParser().parse_string("""
version: "1.0"
name: "test"
steps:
  - id: step1
    type: "set_variable"
    config:
      name: "x"
      value: "10"
""")
        assert workflow.steps[0].config == {"name": "x", "value": "10"}


class TestWorkflowSchemaErrorHandling:
    """Test error handling schema."""

    def test_workflow_with_retry_policy(self):
        """Retry policy should parse correctly."""
        workflow = WorkflowParser().parse_string("""
version: "1.0"
name: "error_handling"
steps:
  - id: flaky_step
    type: "mcp_tool"
    config:
      tool: "shell"
      args:
        command: "exit 1"
    retry:
      max_attempts: 3
      base_delay_seconds: 1.0
      max_delay_seconds: 30.0
      exponential_base: 2.0
    fallback:
      step_id: "fallback_step"
      condition: "on_failure"
  - id: fallback_step
    type: "set_variable"
    config:
      name: "error_handled"
      value: "fallback executed"
""")
        step = workflow.steps[0]
        assert step.retry is not None
        assert step.retry.max_attempts == 3
        assert step.retry.base_delay_seconds == 1.0
        assert step.retry.exponential_base == 2.0

    def test_workflow_with_fallback(self):
        """Fallback step should parse correctly."""
        workflow = WorkflowParser().parse_string("""
version: "1.0"
name: "test"
steps:
  - id: step1
    type: "mcp_tool"
    config:
      tool: "shell"
      args:
        command: "exit 1"
    fallback:
      step_id: "fallback_step"
      condition: "on_failure"
  - id: fallback_step
    type: "set_variable"
    config:
      name: "error_handled"
      value: "fallback executed"
""")
        step = workflow.steps[0]
        assert step.fallback is not None
        assert step.fallback.step_id == "fallback_step"
        assert step.fallback.condition == "on_failure"

    def test_workflow_with_compensation(self):
        """Compensation should parse correctly."""
        workflow = WorkflowParser().parse_string("""
version: "1.0"
name: "test"
steps:
  - id: step1
    type: "set_variable"
    config:
      name: "value"
      value: "done"
    compensation:
      step_id: "cleanup"
      condition: "on_workflow_failure"
  - id: cleanup
    type: "set_variable"
    config:
      name: "cleaned_up"
      value: "true"
""")
        step = workflow.steps[0]
        assert step.compensation is not None
        assert step.compensation.step_id == "cleanup"
        assert step.compensation.condition == "on_workflow_failure"


class TestWorkflowSchemaValidation:
    """Test schema validation rejects invalid workflows."""

    def test_invalid_circular_dependency_rejected(self):
        """Circular dependency should be rejected."""
        workflow = WorkflowParser().parse_string("""
version: "1.0"
name: "circular"
steps:
  - id: step1
    type: "set_variable"
    depends_on: ["step2"]
    config:
      name: "a"
      value: "1"
  - id: step2
    type: "set_variable"
    depends_on: ["step1"]
    config:
      name: "b"
      value: "2"
""")
        result = WorkflowParser().validate(workflow)
        assert not result.valid
        assert any("circular" in e.lower() for e in result.errors)

    def test_invalid_unknown_step_type_rejected(self):
        """Unknown step type should be rejected."""
        from core.workflow.parser import WorkflowParseError
        with pytest.raises(WorkflowParseError):
            WorkflowParser().parse_string("""
version: "1.0"
name: "unknown_step"
steps:
  - id: step1
    type: "unknown_type"
    config:
      name: "x"
      value: "1"
""")

    def test_invalid_missing_dependency_rejected(self):
        """Missing dependency should be rejected."""
        from core.workflow.parser import WorkflowParseError
        with pytest.raises(WorkflowParseError):
            WorkflowParser().parse_string("""
version: "1.0"
name: "missing_dep"
steps:
  - id: step1
    type: "set_variable"
    depends_on: ["nonexistent"]
    config:
      name: "x"
      value: "1"
""")

    def test_invalid_missing_required_field_rejected(self):
        """Missing required field should be rejected."""
        from core.workflow.parser import WorkflowParseError
        with pytest.raises(WorkflowParseError):
            WorkflowParser().parse_string("""
version: "1.0"
name: "missing_field"
steps:
  - type: "set_variable"
    config:
      value: "1"
""")


class TestWorkflowSchemaSerialization:
    """Test schema serialization/deserialization."""

    def test_workflow_roundtrip(self):
        """Workflow should serialize and deserialize correctly."""
        workflow = WorkflowParser().parse_string("""
version: "1.0"
name: "test"
steps:
  - id: step1
    type: "set_variable"
    config:
      name: "x"
      value: "10"
""")
        serialized = workflow.model_dump()
        workflow2 = WorkflowDefinition.model_validate(serialized)
        assert workflow.model_dump() == workflow2.model_dump()

    def test_json_schema_export(self):
        """JSON schema should be exportable."""
        schema = WorkflowDefinition.model_json_schema()
        assert "properties" in schema
        assert "version" in schema["properties"]


class TestWorkflowSchemaVersioning:
    """Test schema versioning."""

    def test_default_version(self):
        """Default version should be 1.0."""
        workflow = WorkflowDefinition(name="test", steps=[
            WorkflowStep(id="step1", type=StepType.SET_VARIABLE, config={"name": "x", "value": "1"})
        ])
        assert workflow.version == "1.0"

    def test_version_field_preserved(self):
        """Custom version should be preserved."""
        workflow = WorkflowDefinition(version="2.0", name="test", steps=[
            WorkflowStep(id="step1", type=StepType.SET_VARIABLE, config={"name": "x", "value": "1"})
        ])
        assert workflow.version == "2.0"


# Test fixtures for valid/invalid workflows
class TestWorkflowFixtures:
    """Test that fixture files exist and are valid."""

    def test_minimal_fixture_exists(self):
        """Minimal fixture should exist."""
        import os
        fixture_path = "tests/workflow/fixtures/minimal.yaml"
        assert os.path.exists(fixture_path)

    def test_invalid_fixtures_exist(self):
        """Invalid fixtures should exist."""
        import os
        invalid_fixtures = [
            "invalid_circular.yaml",
            "invalid_unknown_step.yaml",
            "invalid_missing_dep.yaml",
        ]
        for fixture in invalid_fixtures:
            assert os.path.exists(f"tests/workflow/fixtures/{fixture}")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])