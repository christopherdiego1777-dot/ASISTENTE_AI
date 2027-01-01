"""Workflow Executor - Executes workflow definitions with step-by-step execution."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any
from uuid import uuid4

from core.llm_client import ChatMessage

from .schema import (
    StepResult,
    StepType,
    WorkflowDefinition,
    WorkflowStep,
    parse_branches,
    parse_nested_steps,
)
from .state_store import WorkflowStateStore
from .variables import VariableContext

logger = logging.getLogger(__name__)


@dataclass
class ExecutionContext:
    """Context for workflow execution."""
    run_id: str
    workflow: WorkflowDefinition
    variables: VariableContext
    state_store: WorkflowStateStore
    step_outputs: dict[str, Any] = field(default_factory=dict)
    completed_steps: list[str] = field(default_factory=list)
    failed_steps: list[str] = field(default_factory=list)
    # Nested steps keep their results in the scope of their loop or branch.
    nested: bool = False

    def nest(self, variables: VariableContext | None = None) -> ExecutionContext:
        """Return a context for the inner steps of a loop, condition or branch."""
        return replace(
            self,
            variables=variables or self.variables,
            step_outputs={},
            completed_steps=[],
            failed_steps=[],
            nested=True,
        )


class WorkflowExecutor:
    """Executes workflow definitions with support for all step types."""
    
    def __init__(
        self,
        state_store: WorkflowStateStore | None = None,
        max_parallel_steps: int = 5,
        default_timeout_seconds: float = 300.0,
    ):
        self.state_store = state_store
        self.max_parallel_steps = max_parallel_steps
        self.default_timeout_seconds = default_timeout_seconds
        self._mcp_client = None
        self._llm_client = None
    
    def set_mcp_client(self, client: Any) -> None:
        """Set MCP client for tool execution."""
        self._mcp_client = client
    
    def set_llm_client(self, client: Any) -> None:
        """Set LLM client for LLM calls."""
        self._llm_client = client
    
    async def execute_workflow(
        self,
        workflow: WorkflowDefinition,
        trigger_data: dict | None = None,
        trigger_type: str = "manual",
    ) -> dict:
        """Execute a complete workflow."""
        # Initialize variables with isolated global scope (no shared singleton)
        variables = VariableContext(global_scope={})
        for var_def in workflow.variables:
            if var_def.default is not None:
                variables.set(var_def.name, var_def.default, scope="workflow")
        
        # Add trigger data to variables
        if trigger_data:
            for key, value in trigger_data.items():
                variables.set(key, value, scope="workflow")
        
        # Create workflow run record
        if self.state_store:
            run_id = self.state_store.create_run(
                workflow.name,
                inputs=trigger_data or {}
            )
        else:
            run_id = f"run_{uuid4().hex[:12]}"
        
        # Update run with additional info
        if self.state_store:
            self.state_store.update_run_status(run_id, "running")
            self.state_store.update_variables(run_id, variables.get_all())
        
        context = ExecutionContext(
            run_id=run_id,
            workflow=workflow,
            variables=variables,
            state_store=self.state_store,
        )
        
        try:
            error = await self._run_steps(workflow.steps, context)
        except asyncio.CancelledError:
            if self.state_store:
                self.state_store.update_run_status(run_id, "cancelled")
            raise
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        
        success = error is None
        completed_steps = context.completed_steps
        failed_steps = context.failed_steps
        
        # Finalize run
        final_variables = variables.get_all()
        execution_time = 0.0  # Could track with time.time()
        
        if self.state_store:
            self.state_store.update_variables(run_id, final_variables)
            self.state_store.update_run_status(run_id, "completed" if success else "failed")
            self.state_store.update_run_steps(
                run_id,
                completed_steps=completed_steps,
                failed_steps=failed_steps,
            )
            # Note: error and completed_at would need additional methods in state store
        
        return {
            "success": success,
            "run_id": run_id,
            "workflow_name": workflow.name,
            "variables": final_variables,
            "error": error,
            "completed_steps": completed_steps,
            "failed_steps": failed_steps,
            "execution_time_seconds": execution_time,
        }
    
    async def _run_steps(self, steps: Sequence[WorkflowStep], context: ExecutionContext) -> str | None:
        """Run steps in dependency order and return the error that stopped them, if any.

        Steps of one stage run concurrently on the current event loop, so they can
        share clients bound to that loop.
        """
        step_map = {step.id: step for step in steps}
        limit = asyncio.Semaphore(self.max_parallel_steps)

        async def run(step_id: str) -> StepResult:
            async with limit:
                return await self._execute_step(step_map[step_id], context)

        for stage in self._build_execution_stages(steps):
            results = await asyncio.gather(*(run(step_id) for step_id in stage))
            error = None
            for step_id, result in zip(stage, results, strict=True):
                step = step_map[step_id]
                step_error = None
                if not result.success:
                    step_error = result.error or f"Step {step_id} failed"
                    if step.fallback:
                        result = await self._execute_fallback(
                            step, step_error, context.variables, context.step_outputs
                        )
                if result.success:
                    self._record_output(step, result.output, context)
                    continue
                context.failed_steps.append(step_id)
                error = error or step_error
                if step.compensation:
                    await self._execute_compensation(
                        step, step_error, context.variables, context.step_outputs
                    )

            # Nested steps are reported in the output of the step that contains them.
            if context.state_store and not context.nested:
                context.state_store.update_variables(context.run_id, context.variables.get_all())
                context.state_store.update_run_steps(
                    context.run_id,
                    completed_steps=context.completed_steps,
                    failed_steps=context.failed_steps,
                    current_step=stage[0],
                )
            if error is not None:
                return error
        return None

    @staticmethod
    def _record_output(step: WorkflowStep, output: Any, context: ExecutionContext) -> None:
        """Publish a step output to later steps as ``step_id`` and ``steps.step_id.output``."""
        context.step_outputs[step.id] = output
        # A step named like the variable it sets must not replace the value with its own output.
        if step.type != StepType.SET_VARIABLE or step.config.get("name") != step.id:
            context.variables.set(step.id, output, scope="step" if context.nested else "workflow")
        context.variables.set_step_output(step.id, output)
        context.completed_steps.append(step.id)

    def _build_execution_stages(self, steps: Sequence[WorkflowStep]) -> list[list[str]]:
        """Build execution stages based on dependencies (topological sort with parallel groups).

        Steps without uncompleted dependencies are grouped into the same stage and
        may run in parallel. Within every stage the original declaration order is
        preserved, so execution (and the resulting ``completed_steps`` list) is
        deterministic across processes, independent of Python's hash seed.
        """
        step_map = {step.id: step for step in steps}
        order = {step.id: index for index, step in enumerate(steps)}
        in_degree = {step.id: 0 for step in steps}

        # Calculate in-degrees
        for step in steps:
            for dep in step.depends_on:
                if dep in in_degree:
                    in_degree[step.id] += 1

        stages: list[list[str]] = []
        # Use an ordered list (not a set) to keep the result deterministic.
        remaining = [step.id for step in steps]

        while remaining:
            # Find all steps with in-degree 0 (no uncompleted dependencies)
            current_stage = [
                step_id for step_id in remaining
                if in_degree[step_id] == 0
            ]

            if not current_stage:
                # Circular dependency or error
                raise ValueError("Circular dependency detected in workflow")

            # Stable declaration order within the stage
            current_stage.sort(key=lambda step_id: order[step_id])
            stages.append(current_stage)

            # Remove completed steps and update in-degrees
            for step_id in current_stage:
                remaining.remove(step_id)
                step = step_map[step_id]
                # Find steps that depend on this one
                for other_step in steps:
                    if step_id in other_step.depends_on:
                        in_degree[other_step.id] -= 1

        return stages
    
    async def _execute_step(
        self,
        step: WorkflowStep,
        context: ExecutionContext,
    ) -> StepResult:
        """Execute a single workflow step."""
        # Check condition if present
        if step.condition and not self._evaluate_condition(step.condition, context.variables):
            return StepResult(
                success=True,
                output=None,
                metadata={"skipped": True, "reason": "condition_false"},
            )
        
        # Apply timeout
        timeout = step.timeout_seconds or self.default_timeout_seconds
        
        try:
            if step.type == StepType.SET_VARIABLE:
                return await self._execute_set_variable(step, context)
            elif step.type == StepType.MCP_TOOL:
                return await self._execute_mcp_tool(step, context)
            elif step.type == StepType.LLM_CALL:
                return await self._execute_llm_call(step, context)
            elif step.type == StepType.CONDITIONAL:
                return await self._execute_conditional(step, context)
            elif step.type == StepType.LOOP:
                return await self._execute_loop(step, context)
            elif step.type == StepType.PARALLEL:
                return await self._execute_parallel(step, context)
            elif step.type == StepType.HTTP_REQUEST:
                return await self._execute_http_request(step, context)
            elif step.type == StepType.WAIT:
                return await self._execute_wait(step, context)
            elif step.type == StepType.CUSTOM:
                return await self._execute_custom(step, context)
            else:
                return StepResult(
                    success=False,
                    output=None,
                    error=f"Unknown step type: {step.type}",
                )
        except asyncio.TimeoutError:
            return StepResult(
                success=False,
                output=None,
                error=f"Step timed out after {timeout} seconds",
            )
        except Exception as exc:
            return StepResult(
                success=False,
                output=None,
                error=f"Step execution error: {exc}",
            )
    
    def _evaluate_condition(self, condition: str, variables: VariableContext) -> bool:
        """Evaluate a condition expression."""
        try:
            # Use Jinja2 to evaluate the condition
            rendered = variables.render(condition)
            # Simple truthy check
            return rendered.strip().lower() in ("true", "1", "yes", "on")
        except Exception:
            logger.warning("Could not evaluate the condition %r, treating it as false", condition, exc_info=True)
            return False
    
    async def _execute_set_variable(
        self,
        step: WorkflowStep,
        context: ExecutionContext,
    ) -> StepResult:
        """Execute set_variable step."""
        config = step.config
        name = config.get("name")
        value = config.get("value")
        scope = config.get("scope", "workflow")
        
        if not name:
            return StepResult(success=False, output=None, error="Missing variable name")
        
        # Render value if it's a template
        if isinstance(value, str):
            value = context.variables.render(value)
        
        context.variables.set(name, value, scope=scope)
        
        return StepResult(
            success=True,
            output={"variable": name, "value": value},
            metadata={"scope": scope},
        )
    
    async def _execute_mcp_tool(
        self,
        step: WorkflowStep,
        context: ExecutionContext,
    ) -> StepResult:
        """Execute MCP tool step."""
        if not self._mcp_client:
            return StepResult(
                success=False,
                output=None,
                error="MCP client not configured",
            )
        
        config = step.config
        tool_name = config.get("tool")
        arguments = config.get("arguments", {})
        
        if not tool_name:
            return StepResult(success=False, output=None, error="Missing tool name")
        
        # Render arguments
        rendered_args = {}
        for key, value in arguments.items():
            if isinstance(value, str):
                rendered_args[key] = context.variables.render(value)
            else:
                rendered_args[key] = value
        
        try:
            # Execute tool via MCP client
            result = await self._mcp_client.call_tool(tool_name, rendered_args)
            return StepResult(
                success=True,
                output=result,
                metadata={"tool": tool_name, "arguments": rendered_args},
            )
        except Exception as exc:
            return StepResult(
                success=False,
                output=None,
                error=f"MCP tool error: {exc}",
            )
    
    async def _execute_llm_call(
        self,
        step: WorkflowStep,
        context: ExecutionContext,
    ) -> StepResult:
        """Execute LLM call step."""
        if not self._llm_client:
            return StepResult(
                success=False,
                output=None,
                error="LLM client not configured",
            )
        
        config = step.config
        prompt = config.get("prompt", "")
        model = config.get("model")
        temperature = config.get("temperature")
        max_tokens = config.get("max_tokens")
        output_variable = config.get("output_variable")
        
        if not prompt:
            return StepResult(success=False, output=None, error="Missing prompt")
        
        # Render prompt
        rendered_prompt = context.variables.render(prompt)
        
        try:
            # Omitted options keep the values configured for the assistant.
            options = {
                name: value
                for name, value in (("model", model), ("max_tokens", max_tokens))
                if value is not None
            }
            # The client blocks on the network, so it must stay off the event loop.
            output = await asyncio.to_thread(
                self._llm_client.chat,
                [ChatMessage("user", rendered_prompt)],
                temperature=temperature,
                **options,
            )
            
            # Store in output variable if specified
            if output_variable:
                context.variables.set(output_variable, output, scope="workflow")
            
            return StepResult(
                success=True,
                output=output,
                metadata={
                    "model": model,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "output_variable": output_variable,
                },
            )
        except Exception as exc:
            return StepResult(
                success=False,
                output=None,
                error=f"LLM call error: {exc}",
            )
    
    async def _execute_conditional(
        self,
        step: WorkflowStep,
        context: ExecutionContext,
    ) -> StepResult:
        """Execute conditional step - evaluates condition and routes to branches."""
        condition = step.config.get("condition", "")
        if not condition:
            return StepResult(success=False, output=None, error="Missing condition")
        
        condition_result = self._evaluate_condition(condition, context.variables)
        branch = "then" if condition_result else "else"
        
        # Shares the variables of the workflow, so later steps can read the branch results.
        nested = context.nest()
        error = await self._run_steps(parse_nested_steps(step.config.get(branch)), nested)
        
        return StepResult(
            success=error is None,
            output={
                "condition_result": condition_result,
                "branch": branch,
                "steps": nested.step_outputs,
            },
            error=f"Branch '{branch}' failed: {error}" if error else None,
            metadata={"condition": condition},
        )
    
    async def _execute_loop(
        self,
        step: WorkflowStep,
        context: ExecutionContext,
    ) -> StepResult:
        """Execute loop step - runs the inner steps once per item, in order."""
        config = step.config
        items = config.get("items", config.get("over", []))
        iterator_var = config.get("iterator_variable", config.get("as", "item"))
        max_iterations = config.get("max_iterations", 100)
        
        if isinstance(items, str):
            items = context.variables.evaluate(items)
        if items is None:
            return StepResult(success=False, output=None, error="Loop items are not defined")
        if isinstance(items, tuple | set | range):
            items = list(items)
        elif not isinstance(items, list):
            items = [items]
        if isinstance(max_iterations, str):
            max_iterations = context.variables.evaluate(max_iterations)
        max_iterations = int(max_iterations)
        
        if len(items) > max_iterations:
            logger.warning(
                "Loop '%s' has %d items and only the first %d will run (max_iterations)",
                step.id, len(items), max_iterations,
            )
        
        body = parse_nested_steps(config.get("steps"))
        results = []
        error = None
        for i, item in enumerate(items[:max_iterations]):
            variables = context.variables.child()
            variables.set(iterator_var, item, scope="loop")
            variables.set(f"{iterator_var}_index", i, scope="loop")
            
            nested = context.nest(variables)
            error = await self._run_steps(body, nested)
            results.append({"item": item, "index": i, "steps": nested.step_outputs})
            if error:
                error = f"Iteration {i} failed: {error}"
                break
        
        return StepResult(
            success=error is None,
            output={"iterations": results, "count": len(results)},
            error=error,
            metadata={
                "iterator_variable": iterator_var,
                "max_iterations": max_iterations,
            },
        )
    
    async def _execute_parallel(
        self,
        step: WorkflowStep,
        context: ExecutionContext,
    ) -> StepResult:
        """Execute parallel step - runs multiple branches concurrently."""
        branches = parse_branches(step.config.get("branches"))
        limit = asyncio.Semaphore(self.max_parallel_steps)
        
        async def run(steps: list[WorkflowStep]) -> tuple[dict[str, Any], str | None]:
            nested = context.nest(context.variables.child())
            async with limit:
                error = await self._run_steps(steps, nested)
            return nested.step_outputs, error
        
        results = await asyncio.gather(*(run(steps) for _, steps in branches))
        errors = [
            f"Branch '{name}' failed: {error}"
            for (name, _), (_, error) in zip(branches, results, strict=True)
            if error
        ]
        return StepResult(
            success=not errors,
            output={
                "branches": {
                    name: outputs for (name, _), (outputs, _) in zip(branches, results, strict=True)
                },
                "count": len(branches),
            },
            error="; ".join(errors) or None,
            metadata={"branch_count": len(branches)},
        )
    
    async def _execute_http_request(
        self,
        step: WorkflowStep,
        context: ExecutionContext,
    ) -> StepResult:
        """Execute HTTP request step."""
        import aiohttp
        
        config = step.config
        url = config.get("url", "")
        method = config.get("method", "GET").upper()
        headers = config.get("headers", {})
        body = config.get("body")
        output_variable = config.get("output_variable")
        timeout = config.get("timeout", 30)
        
        if not url:
            return StepResult(success=False, output=None, error="Missing URL")
        
        # Render template values
        rendered_url = context.variables.render(url)
        rendered_headers = {
            k: context.variables.render(v) if isinstance(v, str) else v
            for k, v in headers.items()
        }
        rendered_body = None
        if body:
            rendered_body = context.variables.render(body) if isinstance(body, str) else body
        
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:  # noqa: SIM117
                async with session.request(
                    method,
                    rendered_url,
                    headers=rendered_headers,
                    json=rendered_body if isinstance(rendered_body, dict) else None,
                    data=rendered_body if isinstance(rendered_body, str) else None,
                ) as response:
                    response_data = await response.text()
                    
                    result = {
                        "status": response.status,
                        "headers": dict(response.headers),
                        "body": response_data,
                    }
                    
                    if output_variable:
                        context.variables.set(output_variable, result, scope="workflow")
                    
                    return StepResult(
                        success=200 <= response.status < 300,
                        output=result,
                        metadata={
                            "url": rendered_url,
                            "method": method,
                            "status": response.status,
                        },
                    )
        except Exception as exc:
            return StepResult(
                success=False,
                output=None,
                error=f"HTTP request error: {exc}",
            )
    
    async def _execute_wait(
        self,
        step: WorkflowStep,
        context: ExecutionContext,
    ) -> StepResult:
        """Execute wait step - pauses execution."""
        config = step.config
        duration = config.get("duration", 1)
        
        # Render duration if it's a template
        if isinstance(duration, str):
            duration = float(context.variables.render(duration))
        
        await asyncio.sleep(duration)
        
        return StepResult(
            success=True,
            output={"waited_seconds": duration},
            metadata={"duration": duration},
        )
    
    async def _execute_custom(
        self,
        step: WorkflowStep,
        context: ExecutionContext,
    ) -> StepResult:
        """Execute custom step - extensible for user-defined logic."""
        config = step.config
        handler = config.get("handler")
        
        if not handler:
            return StepResult(success=False, output=None, error="Missing custom handler")
        
        # Custom handlers would be registered externally
        # For now, return config
        return StepResult(
            success=True,
            output={"handler": handler, "config": config},
            metadata={"custom": True},
        )
    
    async def _execute_fallback(
        self,
        step: WorkflowStep,
        error: str,
        variables: VariableContext,
        step_outputs: dict,
    ) -> StepResult:
        """Execute fallback for failed step."""
        if not step.fallback:
            return StepResult(success=False, output=None, error="No fallback configured")
        
        # The schema only defines ``step_id``, which is not supported here yet.
        fallback_type = getattr(step.fallback, "type", None)
        fallback_config = getattr(step.fallback, "config", {})
        
        if fallback_type == "static":
            # Return static value
            value = fallback_config.get("value")
            if isinstance(value, str):
                value = variables.render(value)
            return StepResult(
                success=True,
                output=value,
                metadata={"fallback": "static", "original_error": error},
            )
        elif fallback_type == "step":
            # Execute alternative step (simplified)
            return StepResult(
                success=True,
                output={"fallback": "step", "original_error": error},
                metadata={"fallback_type": "step"},
            )
        elif fallback_type == "skip":
            # Skip the step
            return StepResult(
                success=True,
                output=None,
                metadata={"fallback": "skip", "original_error": error},
            )
        
        return StepResult(
            success=False,
            output=None,
            error=f"Unknown fallback type: {fallback_type}",
        )
    
    async def _execute_compensation(
        self,
        step: WorkflowStep,
        error: str,
        variables: VariableContext,
        step_outputs: dict,
    ) -> None:
        """Execute compensation action for failed step."""
        if not step.compensation:
            return

        # Log compensation action
        # In a full implementation, this would execute rollback/cleanup logic
        # using step.compensation.type and step.compensation.config.
        pass


__all__ = ["WorkflowExecutor", "ExecutionContext"]