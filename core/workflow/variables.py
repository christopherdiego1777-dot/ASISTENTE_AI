"""Variable Context and Jinja2 Templating for Workflow DSL."""

from __future__ import annotations

from collections import ChainMap
from typing import Any
from dataclasses import dataclass
from typing import Any, Callable, ClassVar

from jinja2 import BaseLoader, Undefined, StrictUndefined
from jinja2.sandbox import SandboxedEnvironment
from jinja2 import exceptions


@dataclass
class SecretValue:
    """Wrapper for secret values that masks them in logs."""
    value: str
    
    def __repr__(self) -> str:
        return "SecretValue(***)"
    
    def __str__(self) -> str:
        return "***"


class _GlobalScope:
    """Singleton global scope shared across all VariableContext instances."""
    _instance: ClassVar[dict[str, Any] | None] = None
    
    @classmethod
    def get_instance(cls) -> dict[str, Any]:
        if cls._instance is None:
            cls._instance = {}
        return cls._instance
    
    @classmethod
    def set(cls, key: str, value: Any) -> None:
        cls.get_instance()[key] = value
    
    @classmethod
    def get(cls, key: str, default: Any = None) -> Any:
        return cls.get_instance().get(key, default)
    
    @classmethod
    def delete(cls, key: str) -> bool:
        if key in cls.get_instance():
            del cls.get_instance()[key]
            return True
        return False
    
    @classmethod
    def clear(cls) -> None:
        cls._instance = {}


@dataclass
class SecretValue:
    """Wrapper for secret values that masks them in logs."""
    value: str
    
    def __repr__(self) -> str:
        return "SecretValue(***)"
    
    def __str__(self) -> str:
        return "***"


class VariableContext:
    """
    Variable context with scoped variable storage and Jinja2 templating.
    
    Supports multiple scopes:
    - global: shared across all workflows (singleton)
    - workflow: workflow-level variables
    - step: step-specific variables
    - loop: loop iteration variables
    
    Provides Jinja2 templating with sandboxed environment.
    """
    
    def __init__(self, strict_mode: bool = False):
        # Scope layers: global -> workflow -> step -> loop
        self._scopes: list[dict[str, Any]] = [_GlobalScope.get_instance()]  # global scope at index 0
        self._scope_names: list[str] = ["global"]  # track scope names
        self._strict_mode = False
        self._custom_filters: dict[str, Callable] = {}
        self._secret_keys: set[str] = set()
        self._circular_detection: set[str] = set()
        
        # Create sandboxed Jinja2 environment
        self._env = SandboxedEnvironment(
            loader=BaseLoader(),
            undefined=StrictUndefined if False else Undefined,
            autoescape=False,
        )
        # Add custom filters
        self._env.filters["to_json"] = lambda x: __import__("json").dumps(x)
        self._env.filters["from_json"] = lambda x: __import__("json").loads(x) if x else {}
        self._env.filters["truncate"] = lambda x, length=100: (x[:length] + "...") if len(str(x)) > length else str(x)
        self._env.filters["default"] = lambda x, default="": x if x is not None and x != "" else default

    def set(self, key: str, value: Any, scope: str = "workflow") -> None:
        """Set variable in specified scope."""
        scope_idx = self._get_scope_index(scope)
        self._scopes[scope_idx][key] = value

    def get(self, key: str, default: Any = None, scope: str | None = None) -> Any:
        """Get variable from scope or any parent scope."""
        if scope:
            scope_idx = self._get_scope_index(scope)
            return self._scopes[scope_idx].get(key, default)
        
        # Search from innermost to outermost scope
        for scope_dict in reversed(self._scopes):
            if key in scope_dict:
                return scope_dict[key]
        return default

    def get_global(self, key: str, default: Any = None) -> Any:
        """Get variable from global scope only."""
        return _GlobalScope.get(key, default)

    def set_global(self, key: str, value: Any) -> None:
        """Set variable in global scope (shared across all contexts)."""
        _GlobalScope.set(key, value)

    def delete(self, key: str, scope: str = "workflow") -> bool:
        """Delete variable from specified scope."""
        scope_idx = self._get_scope_index(scope)
        if key in self._scopes[scope_idx]:
            del self._scopes[scope_idx][key]
            return True
        return False

    def set_global(self, key: str, value: Any) -> None:
        """Set variable in global scope (shared across all contexts)."""
        _GlobalScope.set(key, value)

    def set_secret(self, key: str, value: str) -> None:
        """Set a secret value (masked in logs)."""
        self.set(key, SecretValue(value), scope="workflow")
        self._secret_keys.add(key)

    def get_secret(self, key: str) -> str | None:
        """Get secret value (unwrapped)."""
        value = self.get(key)
        if isinstance(value, SecretValue):
            return value.value
        return None

    def is_secret(self, key: str) -> bool:
        """Check if key is a secret."""
        return key in self._secret_keys

    def push_scope(self, scope_name: str, variables: dict[str, Any] | None = None) -> None:
        """Push a new scope onto the stack."""
        self._scopes.append(variables or {})
        self._scope_names.append(scope_name)

    def pop_scope(self) -> dict:
        """Pop the current scope and return its variables."""
        if len(self._scopes) <= 1:
            raise ValueError("Cannot pop global scope")
        self._scope_names.pop()
        return self._scopes.pop()

    def get_scope(self, scope_name: str) -> dict[str, Any]:
        """Get all variables in a specific scope."""
        if scope_name in self._scope_names:
            idx = self._scope_names.index(scope_name)
            return self._scopes[idx].copy()
        return {}

    def get_all(self) -> dict[str, Any]:
        """Get all variables from all scopes, merged (innermost scope wins)."""
        result = {}
        for scope_dict in self._scopes:
            result.update(scope_dict)
        return result

    def _get_scope_index(self, scope: str) -> int:
        """Get index for scope name."""
        scope_map = {
            "global": 0,
            "workflow": 1,
            "step": 2,
            "loop": 3,
        }
        if scope not in scope_map:
            raise ValueError(f"Unknown scope: {scope}. Valid: {list(scope_map.keys())}")
        idx = scope_map[scope]
        # Ensure we have enough scopes
        while len(self._scopes) <= idx:
            self._scopes.append({})
            self._scope_names.append(list(scope_map.keys())[len(self._scopes) - 1])
        return idx

    def add_filter(self, name: str, func: Callable) -> None:
        """Add custom Jinja2 filter."""
        self._env.filters[name] = func

    def set_strict_mode(self, strict: bool) -> None:
        """Enable/disable strict mode (raise on undefined variables)."""
        self._strict_mode = strict
        self._env.undefined = StrictUndefined if strict else Undefined

    def render(self, template: str, additional_context: dict | None = None) -> str:
        """Render Jinja2 template with current context."""
        context = self._build_context(additional_context)
        try:
            template_obj = self._env.from_string(template)
            return template_obj.render(**context)
        except exceptions.TemplateError as e:
            raise ValueError(f"Template error: {e}")

    def render_dict(self, data: Any, additional_context: dict | None = None) -> Any:
        """Recursively render all string values in a dict as templates (secrets masked)."""
        if isinstance(data, dict):
            return {k: self.render_dict(v) for k, v in data.items()}
        elif isinstance(data, list):
            return [self.render_dict(item) for item in data]
        elif isinstance(data, str):
            return self.render(data)
        elif isinstance(data, SecretValue):
            # Unwrap secret values when resolving dicts
            return data.value
        return data

    def resolve_dict(self, data: dict, additional_context: dict | None = None) -> dict:
        """Resolve all template strings in a dict (secrets unwrapped for step configs)."""
        # For resolve_dict, we want to unwrap secrets for step configurations
        # Build context with secrets unwrapped
        context = self._build_context(additional_context, unwrap_secrets=True)
        result = {}
        for k, v in data.items():
            if isinstance(v, str):
                # Render template with secrets unwrapped
                try:
                    template_obj = self._env.from_string(v)
                    result[k] = template_obj.render(**context)
                except exceptions.TemplateError as e:
                    raise ValueError(f"Template error in '{k}': {e}")
            elif isinstance(v, dict):
                result[k] = self.resolve_dict(v, additional_context)
            elif isinstance(v, list):
                result[k] = [self.resolve_dict(item, additional_context) if isinstance(item, dict) else 
                              (self._render_template(item, context) if isinstance(item, str) else item) 
                              for item in v]
            else:
                result[k] = v
        return result
    
    def _render_template(self, template: str, context: dict) -> str:
        """Render a single template with the given context."""
        try:
            template_obj = self._env.from_string(template)
            return template_obj.render(**context)
        except exceptions.TemplateError as e:
            raise ValueError(f"Template error: {e}")

    def _build_context(self, additional_context: dict | None = None, unwrap_secrets: bool = False) -> dict:
        """Build combined context from all scopes."""
        # ChainMap searches from first to last, so order matters: workflow > step > loop
        combined = {}
        for scope in self._scopes:
            for k, v in scope.items():
                if isinstance(v, SecretValue):
                    combined[k] = v.value if unwrap_secrets else v
                else:
                    combined[k] = v
        
        # Add special namespaces - workflow scope should be searched FIRST
        # self._scopes[1:] = [workflow, step, loop] - search workflow first
        context = {
            "variables": ChainMap(*self._scopes[1:]),  # workflow > step > loop
            "steps": StepOutputProxy(self),
            "env": EnvProxy(),
        }
        # Add all variables at top level for convenience
        context.update(combined)
        
        if additional_context:
            context.update(additional_context)
        return context

    def set_step_output(self, step_id: str, output: Any) -> None:
        """Store step output for template access."""
        # Store in step scope
        step_scope_idx = self._get_scope_index("step")
        step_key = f"step_output_{step_id}"
        self._scopes[step_scope_idx][step_key] = output

    def get_step_output(self, step_id: str) -> Any:
        """Get step output."""
        step_scope_idx = self._get_scope_index("step")
        step_key = f"step_output_{step_id}"
        return self._scopes[step_scope_idx].get(step_key)

    def add_filter(self, name: str, func: Callable) -> None:
        """Add custom Jinja2 filter."""
        self._env.filters[name] = func

    def set_strict_mode(self, strict: bool) -> None:
        """Enable/disable strict mode."""
        self._strict_mode = strict
        self._env.undefined = StrictUndefined if strict else Undefined

    def render(self, template: str, additional_context: dict | None = None) -> str:
        """Render Jinja2 template with current context (secrets masked by default)."""
        # Check for circular references in variable dependency graph
        self._check_circular_variables()
        
        # Check for circular references in template string
        if template in self._circular_detection:
            raise ValueError(f"Circular reference detected in template: {template}")
        
        self._circular_detection.add(template)
        try:
            # Don't unwrap secrets for general template rendering (security)
            context = self._build_context(additional_context, unwrap_secrets=False)
            return self._render_with_circular_check(template, context, set())
        except exceptions.TemplateError as e:
            raise ValueError(f"Template error: {e}")
        finally:
            self._circular_detection.discard(template)
    
    def _check_circular_variables(self) -> None:
        """Check for circular references in variable dependency graph."""
        # Build variable dependency graph from all scopes
        var_deps: dict[str, set[str]] = {}
        
        # Collect all variables from all scopes
        all_vars = {}
        for scope in self._scopes:
            all_vars.update(scope)
        
        # Build dependency graph: for each variable, find variable references in its value
        import re
        # Match {{ var }}, {{ variables.var }}, {{ steps.step.output }}
        var_pattern = re.compile(r'\{\{\s*(?:variables\.)?(\w+)\s*\}\}')
        step_pattern = re.compile(r'\{\{\s*steps\.(\w+)\.output\s*\}\}')
        
        for var_name, value in all_vars.items():
            if isinstance(value, str):
                # Find variable references
                var_refs = var_pattern.findall(value)
                step_refs = step_pattern.findall(value)
                deps = set(var_refs) | set(step_refs)
                if deps:
                    var_deps[var_name] = deps
        
        # Check for cycles using DFS
        visited = set()
        rec_stack = set()
        
        def visit(node: str) -> None:
            if node in rec_stack:
                raise ValueError(f"Circular reference detected involving variable '{node}'")
            if node in visited:
                return
            visited.add(node)
            rec_stack.add(node)
            for dep in var_deps.get(node, []):
                visit(dep)
            rec_stack.remove(node)
        
        for var_name in var_deps:
            if var_name not in visited:
                visit(var_name)
    
    def _render_with_circular_check(self, template: str, context: dict, visited: set | None = None) -> str:
        """Internal render with circular reference tracking for variable values."""
        if visited is None:
            visited = set()
        
        # Create a unique key for this template + context combination
        context_key = f"{template}:{id(context)}"
        if context_key in visited:
            raise ValueError(f"Circular reference detected in template variable: {template}")
        
        visited.add(context_key)
        try:
            template_obj = self._env.from_string(template)
            return template_obj.render(**context)
        except exceptions.TemplateError as e:
            raise ValueError(f"Template error: {e}")
        finally:
            visited.discard(context_key)

    def render_dict(self, data: Any, additional_context: dict | None = None) -> Any:
        """Recursively render all string values in a dict as templates (secrets masked)."""
        if isinstance(data, dict):
            return {k: self.render_dict(v) for k, v in data.items()}
        elif isinstance(data, list):
            return [self.render_dict(item) for item in data]
        elif isinstance(data, str):
            return self.render(data)
        elif isinstance(data, SecretValue):
            # Unwrap secret values when resolving dicts
            return data.value
        return data

    def resolve_dict(self, data: dict, additional_context: dict | None = None) -> dict:
        """Resolve all template strings in a dict (secrets unwrapped for step configs)."""
        # For resolve_dict, we want to unwrap secrets for step configurations
        # Build context with secrets unwrapped
        context = self._build_context(additional_context, unwrap_secrets=True)
        result = {}
        for k, v in data.items():
            if isinstance(v, str):
                # Render template with secrets unwrapped
                try:
                    template_obj = self._env.from_string(v)
                    result[k] = template_obj.render(**context)
                except exceptions.TemplateError as e:
                    raise ValueError(f"Template error in '{k}': {e}")
            elif isinstance(v, dict):
                result[k] = self.resolve_dict(v, additional_context)
            elif isinstance(v, list):
                result[k] = [self.resolve_dict(item, additional_context) if isinstance(item, dict) else 
                              (self._render_template(item, context) if isinstance(item, str) else item) 
                              for item in v]
            else:
                result[k] = v
        return result
    
    def _render_template(self, template: str, context: dict) -> str:
        """Render a single template with the given context."""
        try:
            template_obj = self._env.from_string(template)
            return template_obj.render(**context)
        except exceptions.TemplateError as e:
            raise ValueError(f"Template error: {e}")

    def _build_context(self, additional_context: dict | None = None, unwrap_secrets: bool = False) -> dict:
        """Build combined context from all scopes."""
        # ChainMap searches from first to last, so order matters: workflow > step > loop
        combined = {}
        for scope in self._scopes:
            for k, v in scope.items():
                if isinstance(v, SecretValue):
                    combined[k] = v.value if unwrap_secrets else v
                else:
                    combined[k] = v
        
        # Add special namespaces - workflow scope should be searched FIRST
        # self._scopes[1:] = [workflow, step, loop] - search workflow first
        context = {
            "variables": ChainMap(*self._scopes[1:]),  # workflow > step > loop
            "steps": StepOutputProxy(self),
            "env": EnvProxy(),
        }
        # Add all variables at top level for convenience
        context.update(combined)
        
        if additional_context:
            context.update(additional_context)
        return context

    def set_step_output(self, step_id: str, output: Any) -> None:
        """Store step output for template access."""
        # Store in step scope
        step_scope_idx = self._get_scope_index("step")
        step_key = f"step_output_{step_id}"
        self._scopes[step_scope_idx][step_key] = output

    def get_step_output(self, step_id: str) -> Any:
        """Get step output."""
        step_scope_idx = self._get_scope_index("step")
        step_key = f"step_output_{step_id}"
        return self._scopes[step_scope_idx].get(step_key)

    def add_filter(self, name: str, func: Callable) -> None:
        """Add custom Jinja2 filter."""
        self._env.filters[name] = func

    def set_strict_mode(self, strict: bool) -> None:
        """Enable/disable strict mode."""
        self._strict_mode = strict
        self._env.undefined = StrictUndefined if strict else Undefined

    def __repr__(self) -> str:
        # Mask secrets in representation
        items = []
        for i, (scope_dict, name) in enumerate(zip(self._scopes, self._scope_names)):
            masked = {}
            for k, v in scope_dict.items():
                if isinstance(v, SecretValue):
                    masked[k] = "SecretValue(***)"
                else:
                    masked[k] = v
            items.append(f"{name}: {masked}")
        return f"VariableContext({', '.join(items)})"


# Proxy classes for template access
class StepOutputProxy:
    """Proxy to access step outputs in templates."""
    
    def __init__(self, context: VariableContext):
        self._context = context
    
    def __getattr__(self, name: str) -> Any:
        output = self._context.get_step_output(name)
        if output is None:
            return MissingStepOutput(name)
        # Return a wrapper that allows attribute access on the output
        return StepOutputWrapper(output)


class StepOutputWrapper:
    """Wrapper to allow attribute access on step output."""
    
    def __init__(self, output: Any):
        self._output = output
    
    def __getattr__(self, name: str) -> Any:
        # Special handling for 'output' attribute - return the wrapped output itself
        if name == "output":
            return self._output
        
        if isinstance(self._output, dict) and name in self._output:
            value = self._output[name]
            # If the value is a dict, wrap it for further attribute access
            if isinstance(value, dict):
                return StepOutputWrapper(value)
            return value
        # Check if it's an object with the attribute
        if hasattr(self._output, name):
            value = getattr(self._output, name)
            if isinstance(value, dict):
                return StepOutputWrapper(value)
            return value
        # Return a missing proxy for chained access
        return MissingStepOutput(f"output.{name}")


class MissingStepOutput:
    """Proxy for missing step output."""
    
    def __init__(self, name: str):
        self._name = name
    
    def __getattr__(self, name: str) -> Any:
        return MissingStepOutput(f"{self._name}.{name}")
    
    def __getitem__(self, key: str) -> Any:
        return MissingStepOutput(f"{self._name}[{key}]")
    
    def __bool__(self) -> bool:
        return False
    
    def __str__(self) -> str:
        return ""


class EnvProxy:
    """Proxy for environment variable access in templates."""
    
    def __getattr__(self, name: str) -> str:
        import os
        return os.environ.get(name, "")
    
    def __getitem__(self, key: str) -> str:
        import os
        return os.environ.get(key, "")


# Re-export for convenience
from jinja2 import BaseLoader, Undefined, StrictUndefined
from jinja2.sandbox import SandboxedEnvironment
from jinja2.exceptions import TemplateError

# Import exceptions
from jinja2 import exceptions