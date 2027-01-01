"""Workflow DSL Schema - Pydantic models for workflow definitions."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator, model_validator


class StepType(str, Enum):
    """Supported step types in the workflow."""
    SET_VARIABLE = "set_variable"
    MCP_TOOL = "mcp_tool"
    LLM_CALL = "llm_call"
    CONDITIONAL = "conditional"
    LOOP = "loop"
    PARALLEL = "parallel"
    HTTP_REQUEST = "http_request"
    CUSTOM = "custom"
    WAIT = "wait"


class TriggerType(str, Enum):
    """Supported trigger types."""
    CRON = "cron"
    FILE_WATCH = "file_watch"
    WEBHOOK = "webhook"
    MANUAL = "manual"
    PLUGIN_EVENT = "plugin_event"


class VariableType(str, Enum):
    """Supported variable types."""
    STRING = "string"
    NUMBER = "number"
    BOOLEAN = "boolean"
    OBJECT = "object"
    ARRAY = "array"


class RetryPolicy(BaseModel):
    """Retry policy for step execution."""
    max_attempts: int = Field(default=3, ge=1, le=10)
    base_delay_seconds: float = Field(default=1.0, ge=0.1, le=300.0)
    max_delay_seconds: float = Field(default=60.0, ge=1.0, le=3600.0)
    exponential_base: float = Field(default=2.0, ge=1.0, le=10.0)
    jitter: bool = True


class FallbackConfig(BaseModel):
    """Fallback step configuration."""
    step_id: str
    condition: str = Field(default="on_failure", pattern="^(on_failure|on_timeout|always)$")


class CompensationConfig(BaseModel):
    """Compensation/rollback configuration."""
    step_id: str
    condition: str = Field(default="on_workflow_failure", pattern="^(on_workflow_failure|on_step_failure)$")


class WorkflowVariable(BaseModel):
    """Variable definition for workflow."""
    name: str = Field(..., min_length=1)
    type: VariableType = VariableType.STRING
    default: Any = None
    secret: bool = False
    description: str = ""

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        if not v.isidentifier():
            raise ValueError("Variable name must be a valid Python identifier")
        return v


class CronTriggerConfig(BaseModel):
    """Cron trigger configuration."""
    expression: str
    timezone: str = "UTC"


class FileWatchTriggerConfig(BaseModel):
    """File watch trigger configuration."""
    paths: list[str] = Field(..., min_length=1)
    events: list[str] = Field(default_factory=lambda: ["modified", "created"])
    recursive: bool = True


class WebhookTriggerConfig(BaseModel):
    """Webhook trigger configuration."""
    path: str
    secret: str | None = None


class PluginEventTriggerConfig(BaseModel):
    """Plugin event trigger configuration."""
    plugin: str
    event: str


class ManualTriggerConfig(BaseModel):
    """Manual trigger configuration."""
    pass


class WorkflowTrigger(BaseModel):
    """Trigger configuration for workflow."""
    id: str = Field(default_factory=lambda: f"trigger_{uuid4().hex[:8]}")
    type: TriggerType
    name: str = ""
    description: str = ""
    enabled: bool = True
    config: Any = Field(default_factory=dict)

    @field_validator("config")
    @classmethod
    def validate_config(cls, v: Any, info) -> Any:
        trigger_type = info.data.get("type")
        if trigger_type == TriggerType.CRON:
            if not isinstance(v, dict):
                raise ValueError("Cron trigger config must be a dict")
            return CronTriggerConfig(**v)
        elif trigger_type == TriggerType.FILE_WATCH:
            if not isinstance(v, dict):
                raise ValueError("File watch trigger config must be a dict")
            return FileWatchTriggerConfig(**v)
        elif trigger_type == TriggerType.WEBHOOK:
            if not isinstance(v, dict):
                raise ValueError("Webhook trigger config must be a dict")
            return WebhookTriggerConfig(**v)
        elif trigger_type == TriggerType.PLUGIN_EVENT:
            if not isinstance(v, dict):
                raise ValueError("Plugin event trigger config must be a dict")
            return PluginEventTriggerConfig(**v)
        elif trigger_type == TriggerType.MANUAL:
            return ManualTriggerConfig()
        return v


class WorkflowStep(BaseModel):
    """Step definition in workflow."""
    id: str
    name: str = ""
    type: StepType
    description: str = ""
    depends_on: list[str] = Field(default_factory=list)
    timeout_seconds: float = Field(default=30.0, gt=0, le=3600)
    retry: RetryPolicy | None = None
    fallback: FallbackConfig | None = None
    compensation: CompensationConfig | None = None
    condition: str = ""
    config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("id")
    @classmethod
    def validate_id(cls, v: str) -> str:
        if not v or not v.isidentifier():
            raise ValueError("Step ID must be a valid Python identifier")
        return v


    @model_validator(mode="after")
    def validate_nested_steps(self) -> WorkflowStep:
        """Reject malformed inner steps when the workflow loads, not when it runs."""
        if self.type == StepType.CONDITIONAL:
            parse_nested_steps(self.config.get("then"))
            parse_nested_steps(self.config.get("else"))
        elif self.type == StepType.LOOP:
            parse_nested_steps(self.config.get("steps"))
        elif self.type == StepType.PARALLEL:
            parse_branches(self.config.get("branches"))
        return self


def parse_nested_steps(raw: Any) -> list[WorkflowStep]:
    """Validate the inner steps of a loop, condition or branch.

    Inner steps follow the rules of a workflow: unique ids and dependencies
    that refer to steps of the same group.
    """
    if not raw:
        return []
    if not isinstance(raw, list):
        raise ValueError("Nested steps must be a list")
    return WorkflowDefinition(name="nested", steps=raw).steps


def parse_branches(raw: Any) -> list[tuple[str, list[WorkflowStep]]]:
    """Validate parallel branches and return them as ``(name, steps)`` pairs.

    A branch is a list of steps, a mapping with ``steps`` and an optional
    ``name``, or a single step.
    """
    if not raw:
        return []
    if not isinstance(raw, list):
        raise ValueError("Parallel branches must be a list")
    branches: list[tuple[str, list[WorkflowStep]]] = []
    for index, branch in enumerate(raw):
        name = f"branch_{index}"
        if isinstance(branch, dict) and "steps" in branch:
            name = str(branch.get("name") or name)
            steps = branch["steps"]
        elif isinstance(branch, dict):
            steps = [branch]
        else:
            steps = branch
        branches.append((name, parse_nested_steps(steps)))
    names = [name for name, _ in branches]
    if len(names) != len(set(names)):
        raise ValueError("Parallel branch names must be unique")
    return branches


class WorkflowDefinition(BaseModel):
    """Complete workflow definition."""
    version: str = "1.0"
    name: str = Field(..., min_length=1)
    description: str = ""
    variables: list[WorkflowVariable] = Field(default_factory=list)
    triggers: list[WorkflowTrigger] = Field(default_factory=list)
    steps: list[WorkflowStep] = Field(default_factory=list)
    max_parallel_steps: int = Field(default=5, ge=1, le=50)
    default_timeout_seconds: float = Field(default=300.0, gt=0, le=86400)
    checkpoint_interval: int = Field(default=1, ge=1)

    @field_validator("steps")
    @classmethod
    def validate_steps_unique_ids(cls, v: list[WorkflowStep]) -> list[WorkflowStep]:
        ids = [step.id for step in v]
        if len(ids) != len(set(ids)):
            raise ValueError("Step IDs must be unique")
        return v

    @model_validator(mode="after")
    def validate_dependencies(self) -> WorkflowDefinition:
        step_ids = {step.id for step in self.steps}
        for step in self.steps:
            for dep in step.depends_on:
                if dep not in step_ids:
                    raise ValueError(f"Step '{step.id}' depends on unknown step '{dep}'")
        return self


class WorkflowRun(BaseModel):
    """Workflow execution run record."""
    id: str = Field(default_factory=lambda: f"run_{uuid4().hex[:12]}")
    workflow_name: str
    workflow_version: str = "1.0"
    status: str = "pending"
    trigger_type: str = "manual"
    trigger_data: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    completed_at: datetime | None = None
    error: str | None = None
    variables: dict[str, Any] = Field(default_factory=dict)
    current_step: str | None = None
    completed_steps: list[str] = Field(default_factory=list)
    failed_steps: list[str] = Field(default_factory=list)


class StepExecution(BaseModel):
    """Step execution record."""
    id: str = Field(default_factory=lambda: f"step_{uuid4().hex[:12]}")
    run_id: str
    step_id: str
    step_type: str
    status: str = "pending"
    input_data: dict[str, Any] = Field(default_factory=dict)
    output_data: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    retry_count: int = 0
    retry_after: float | None = None


class StepResult(BaseModel):
    """Result of a step execution."""
    success: bool
    output: Any = None
    error: str | None = None
    outputs: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class WorkflowResult(BaseModel):
    """Result of a workflow execution."""
    success: bool
    run_id: str
    workflow_name: str
    variables: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    completed_steps: list[str] = Field(default_factory=list)
    failed_steps: list[str] = Field(default_factory=list)
    execution_time_seconds: float = 0.0


# Export all models
__all__ = [
    "StepType",
    "TriggerType",
    "VariableType",
    "RetryPolicy",
    "FallbackConfig",
    "CompensationConfig",
    "WorkflowVariable",
    "CronTriggerConfig",
    "FileWatchTriggerConfig",
    "WebhookTriggerConfig",
    "PluginEventTriggerConfig",
    "ManualTriggerConfig",
    "WorkflowTrigger",
    "WorkflowStep",
    "WorkflowVariable",
    "WorkflowDefinition",
    "WorkflowRun",
    "StepExecution",
    "WorkflowResult",
    "StepResult",
]