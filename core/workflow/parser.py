"""Workflow YAML Parser - Parse and validate workflow YAML files."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import re

import yaml
from pydantic import BaseModel, Field, ValidationError as PydanticValidationError

from .schema import WorkflowDefinition, WorkflowStep, WorkflowTrigger, WorkflowVariable


class WorkflowParseError(Exception):
    """Custom exception for workflow parsing errors."""
    pass


class ValidationResult(BaseModel):
    """Result of workflow validation."""
    valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class WorkflowParser:
    """Parse and validate workflow YAML files."""

    def __init__(self):
        pass

    def parse_string(self, yaml_content: str) -> WorkflowDefinition:
        """Parse YAML string and validate against schema."""
        try:
            data = yaml.safe_load(yaml_content)
        except yaml.YAMLError as e:
            raise WorkflowParseError(f"Invalid YAML: {e}")

        if not isinstance(data, dict):
            raise WorkflowParseError("Workflow YAML must be a mapping")

        # Validate required fields
        if "version" not in data:
            raise WorkflowParseError("Missing required field: version")
        if "name" not in data:
            raise WorkflowParseError("Missing required field: name")
        if "steps" not in data:
            raise WorkflowParseError("Missing required field: steps")

        try:
            workflow = WorkflowDefinition(**data)
            return workflow
        except PydanticValidationError as e:
            raise WorkflowParseError(f"Schema validation failed: {e}")
        except Exception as e:
            raise WorkflowParseError(f"Schema validation failed: {e}")

    def parse_file(self, path: Path) -> WorkflowDefinition:
        """Parse YAML file and validate against schema."""
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"Workflow file not found: {path}")
        if not path.is_file():
            raise WorkflowParseError(f"Path is not a file: {path}")

        content = path.read_text(encoding="utf-8")
        return self.parse_string(content)

    def validate(self, definition: WorkflowDefinition) -> ValidationResult:
        """Deep validation of workflow definition."""
        result = ValidationResult(valid=True)

        # Check for circular dependencies
        try:
            self._check_circular_dependencies(definition)
        except ValueError as e:
            result.valid = False
            result.errors.append(f"Circular dependency detected: {e}")

        # Check for undefined step references
        step_ids = {step.id for step in definition.steps}
        for step in definition.steps:
            for dep in step.depends_on:
                if dep not in step_ids:
                    result.valid = False
                    result.errors.append(f"Step '{step.id}' depends on unknown step '{dep}'")

        # Check for undefined variable references in step configs
        var_names = {var.name for var in definition.variables}
        for step in definition.steps:
            if step.config:
                self._check_variable_references(step.config, var_names, step.id, result)

        return result

    def _check_circular_dependencies(self, definition: WorkflowDefinition) -> None:
        """Check for circular dependencies in step graph."""
        step_map = {step.id: step for step in definition.steps}
        visited = set()
        rec_stack = set()

        def visit(step_id: str) -> None:
            if step_id in rec_stack:
                raise ValueError(f"Circular dependency detected involving step '{step_id}'")
            if step_id in visited:
                return
            visited.add(step_id)
            rec_stack.add(step_id)
            step = step_map.get(step_id)
            if step:
                for dep in step.depends_on:
                    visit(dep)
            rec_stack.remove(step_id)

        for step in definition.steps:
            if step.id not in visited:
                visit(step.id)

    def _check_variable_references(self, config: dict, var_names: set, step_id: str, result: ValidationResult) -> None:
        """Check for undefined variable references in config."""
        if isinstance(config, dict):
            for key, value in config.items():
                if isinstance(value, str):
                    # Check for {{ variables.var }} patterns
                    var_refs = re.findall(r'\{\{\s*variables\.(\w+)\s*\}\}', value)
                    for var_name in var_refs:
                        if var_name not in var_names:
                            result.warnings.append(f"Step '{step_id}' references undefined variable '{var_name}'")
                    # Check for {{ steps.step.output }} patterns
                    step_refs = re.findall(r'\{\{\s*steps\.(\w+)\.output\s*\}\}', value)
                    for step_name in step_refs:
                        pass  # Valid reference, will be validated at runtime
                elif isinstance(value, dict):
                    self._check_variable_references(value, var_names, step_id, result)
        elif isinstance(config, list):
            for item in config:
                if isinstance(item, dict):
                    self._check_variable_references(item, var_names, step_id, result)