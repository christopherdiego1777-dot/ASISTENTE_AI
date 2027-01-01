"""Workflow DSL module for ASISTENTE_AI."""

from __future__ import annotations

from .executor import ExecutionContext, WorkflowExecutor
from .parser import ValidationResult, WorkflowParser
from .schema import (
    CompensationConfig,
    FallbackConfig,
    RetryPolicy,
    StepExecution,
    StepResult,
    StepType,
    TriggerType,
    VariableType,
    WorkflowDefinition,
    WorkflowResult,
    WorkflowRun,
    WorkflowStep,
    WorkflowTrigger,
    WorkflowVariable,
)
from .service import WorkflowService
from .state_store import WorkflowStateStore
from .variables import SecretValue, VariableContext

__all__ = [
    "WorkflowDefinition",
    "WorkflowTrigger",
    "WorkflowVariable",
    "WorkflowStep",
    "StepType",
    "TriggerType",
    "VariableType",
    "RetryPolicy",
    "FallbackConfig",
    "CompensationConfig",
    "WorkflowRun",
    "StepExecution",
    "WorkflowResult",
    "StepResult",
    "WorkflowParser",
    "ValidationResult",
    "VariableContext",
    "SecretValue",
    "WorkflowService",
    "WorkflowStateStore",
    "WorkflowExecutor",
    "ExecutionContext",
]