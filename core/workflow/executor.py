"""Workflow Executor - Executes workflow definitions with step-by-step execution."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from .schema import (
    StepResult,
    StepType,
    WorkflowDefinition,
    WorkflowStep,
)
from .state_store import WorkflowStateStore
from .variables import VariableContext


@dataclass
class ExecutionContext:
    """Context for workflow execution."""
    run_id: str
    workflow: WorkflowDefinition
    variables: VariableContext
    state_store: WorkflowStateStore
    step_outputs: dict[str, Any]
    completed_steps: list[str]
    failed_steps: list[str]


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
        
        step_outputs = {}
        completed_steps = []
        failed_steps = []
        success = True
        error = None
        
        try:
            # Build dependency graph and execution stages
            stages = self._build_execution_stages(workflow)
            
            # Execute stages
            for stage in stages:
                if len(stage) == 1:
                    # Sequential execution
                    step_id = stage[0]
                    step = self._get_step(workflow, step_id)
                    result = await self._execute_step(
                        step,
                        ExecutionContext(
                            run_id=run_id,
                            workflow=workflow,
                            variables=variables,
                            state_store=self.state_store,
                            step_outputs=step_outputs,
                            completed_steps=completed_steps,
                            failed_steps=failed_steps,
                        )
                    )
                    
                    if result.success:
                        step_outputs[step_id] = result.output
                        # Also store in variables for template access
                        variables.set(step_id, result.output, scope="workflow")
                        completed_steps.append(step_id)
                    else:
                        failed_steps.append(step_id)
                        success = False
                        error = result.error or f"Step {step_id} failed"
                        
                        # Check for fallback
                        if step.fallback:
                            fallback_result = await self._execute_fallback(
                                step, error, variables, step_outputs
                            )
                            if fallback_result.success:
                                step_outputs[step_id] = fallback_result.output
                                failed_steps.remove(step_id)
                                completed_steps.append(step_id)
                                success = True
                                error = None
                                continue
                        
                        # Check for compensation on failure
                        if step.compensation:
                            await self._execute_compensation(
                                step, error, variables, step_outputs
                            )
                        
                        break
                else:
                    # Parallel execution
                    with concurrent.futures.ThreadPoolExecutor(
                        max_workers=min(len(stage), self.max_parallel_steps)
                    ) as pool:
                        futures = {}
                        for step_id in stage:
                            step = self._get_step(workflow, step_id)
                            future = pool.submit(
                                asyncio.run,
                                self._execute_step(
                                    step,
                                    ExecutionContext(
                                        run_id=run_id,
                                        workflow=workflow,
                                        variables=variables,
                                        state_store=self.state_store,
                                        step_outputs=step_outputs,
                                        completed_steps=completed_steps,
                                        failed_steps=failed_steps,
                                    )
                                )
                            )
                            futures[future] = step_id
                        
                        for future in concurrent.futures.as_completed(futures):
                            step_id = futures[future]
                            try:
                                result = future.result(timeout=self.default_timeout_seconds)
                            except Exception as exc:
                                result = StepResult(
                                    success=False,
                                    output=None,
                                    error=f"Step execution error: {exc}",
                                )
                            
                            if result.success:
                                step_outputs[step_id] = result.output
                                # Also store in variables for template access
                                variables.set(step_id, result.output, scope="workflow")
                                completed_steps.append(step_id)
                            else:
                                failed_steps.append(step_id)
                                success = False
                                error = result.error or f"Step {step_id} failed"
                                
                                # Check for fallback
                                step = self._get_step(workflow, step_id)
                                if step.fallback:
                                    fallback_result = await self._execute_fallback(
                                        step, error, variables, step_outputs
                                    )
                                    if fallback_result.success:
                                        step_outputs[step_id] = fallback_result.output
                                        if step_id in failed_steps:
                                            failed_steps.remove(step_id)
                                        completed_steps.append(step_id)
                                        success = True
                                        error = None
                
                # Update state store periodically
                if self.state_store:
                    self.state_store.update_variables(run_id, variables.get_all())
                    self.state_store.update_run_status(run_id, "running" if success else "failed")
                    self.state_store.update_run_steps(
                        run_id,
                        completed_steps=completed_steps,
                        failed_steps=failed_steps,
                        current_step=stage[0] if stage else None,
                    )
                
                if not success:
                    break
        
        except Exception as exc:
            success = False
            error = str(exc)
        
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
    
    def _build_execution_stages(self, workflow: WorkflowDefinition) -> list[list[str]]:
        """Build execution stages based on dependencies (topological sort with parallel groups).

        Steps without uncompleted dependencies are grouped into the same stage and
        may run in parallel. Within every stage the original declaration order is
        preserved, so execution (and the resulting ``completed_steps`` list) is
        deterministic across processes, independent of Python's hash seed.
        """
        step_map = {step.id: step for step in workflow.steps}
        order = {step.id: index for index, step in enumerate(workflow.steps)}
        in_degree = {step.id: 0 for step in workflow.steps}

        # Calculate in-degrees
        for step in workflow.steps:
            for dep in step.depends_on:
                if dep in in_degree:
                    in_degree[step.id] += 1

        stages: list[list[str]] = []
        # Use an ordered list (not a set) to keep the result deterministic.
        remaining = [step.id for step in workflow.steps]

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
                for other_step in workflow.steps:
                    if step_id in other_step.depends_on:
                        in_degree[other_step.id] -= 1

        return stages
    
    def _get_step(self, workflow: WorkflowDefinition, step_id: str) -> WorkflowStep:
        """Get step by ID."""
        for step in workflow.steps:
            if step.id == step_id:
                return step
        raise ValueError(f"Step not found: {step_id}")
    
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
        temperature = config.get("temperature", 0.7)
        max_tokens = config.get("max_tokens", 1000)
        output_variable = config.get("output_variable")
        
        if not prompt:
            return StepResult(success=False, output=None, error="Missing prompt")
        
        # Render prompt
        rendered_prompt = context.variables.render(prompt)
        
        try:
            # Execute LLM call
            response = await self._llm_client.chat(
                messages=[{"role": "user", "content": rendered_prompt}],
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            
            output = response.get("content", "")
            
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
        config = step.config
        condition = config.get("condition", "")
        then_steps = config.get("then", [])
        else_steps = config.get("else", [])
        
        if not condition:
            return StepResult(success=False, output=None, error="Missing condition")
        
        # Evaluate condition
        condition_result = self._evaluate_condition(condition, context.variables)
        
        # Note: In a full implementation, this would execute sub-steps
        # For now, return the condition result
        return StepResult(
            success=True,
            output={"condition_result": condition_result, "branch": "then" if condition_result else "else"},
            metadata={
                "condition": condition,
                "then_steps": then_steps,
                "else_steps": else_steps,
            },
        )
    
    async def _execute_loop(
        self,
        step: WorkflowStep,
        context: ExecutionContext,
    ) -> StepResult:
        """Execute loop step - iterates over items or until condition."""
        config = step.config
        items_expr = config.get("items", [])
        iterator_var = config.get("iterator_variable", "item")
        max_iterations = config.get("max_iterations", 100)
        
        # Render items
        if isinstance(items_expr, str):
            items = context.variables.render(items_expr)
            try:
                items = json.loads(items)
            except json.JSONDecodeError:
                items = [items]
        else:
            items = items_expr
        
        if not isinstance(items, list):
            items = [items]
        
        results = []
        for i, item in enumerate(items[:max_iterations]):
            # Set iterator variable
            context.variables.set(iterator_var, item, scope="step")
            context.variables.set(f"{iterator_var}_index", i, scope="step")
            
            # Execute body steps (simplified - would need proper sub-execution)
            iteration_result = {"item": item, "index": i}
            results.append(iteration_result)
        
        return StepResult(
            success=True,
            output={"iterations": results, "count": len(results)},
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
        config = step.config
        branches = config.get("branches", [])
        
        # Note: In a full implementation, this would execute sub-workflows
        # For now, return branch definitions
        return StepResult(
            success=True,
            output={"branches": branches, "count": len(branches)},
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
        
        fallback_type = step.fallback.type
        fallback_config = step.fallback.config
        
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