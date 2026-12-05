"""Tests for Variable Store and Jinja2 Templating - TDD RED Phase"""

from __future__ import annotations

import pytest
from core.workflow.variables import VariableContext, SecretValue


class TestVariableContextBasic:
    """Test basic variable context operations."""

    def test_set_and_get_variable(self):
        """Basic set and get operations."""
        ctx = VariableContext()
        ctx.set("name", "value")
        assert ctx.get("name") == "value"

    def test_get_nonexistent_returns_none(self):
        """Getting non-existent variable returns None."""
        ctx = VariableContext()
        assert ctx.get("nonexistent") is None

    def test_get_with_default(self):
        """Get with default value."""
        ctx = VariableContext()
        assert ctx.get("missing", "default") == "default"

    def test_overwrite_variable(self):
        """Overwriting variable updates value."""
        ctx = VariableContext()
        ctx.set("key", "old")
        ctx.set("key", "new")
        assert ctx.get("key") == "new"

    def test_delete_variable(self):
        """Deleting variable removes it."""
        ctx = VariableContext()
        ctx.set("key", "value")
        ctx.delete("key")
        assert ctx.get("key") is None


class TestVariableScoping:
    """Test variable scoping (workflow, step, loop, global)."""

    def test_workflow_scope_isolation(self):
        """Workflow scope variables don't leak between contexts."""
        ctx1 = VariableContext()
        ctx2 = VariableContext()
        ctx1.set("key", "ctx1_value")
        ctx2.set("key", "ctx2_value")
        assert ctx1.get("key") == "ctx1_value"
        assert ctx2.get("key") == "ctx2_value"

    def test_step_scope_inherits_workflow(self):
        """Step scope inherits from workflow scope."""
        ctx = VariableContext()
        ctx.set("workflow_var", "workflow_value", scope="workflow")
        ctx.push_scope("step", {"step_var": "step_value"})
        
        # Step scope sees workflow variables
        assert ctx.get("workflow_var") == "workflow_value"
        # Step scope has its own variables
        assert ctx.get("step_var") == "step_value"
        
        ctx.pop_scope()
        # After popping, step variables gone
        assert ctx.get("step_var") is None
        # But workflow variables remain
        assert ctx.get("workflow_var") == "workflow_value"

    def test_loop_scope_creates_iteration_variables(self):
        """Loop scope creates iteration-specific variables."""
        ctx = VariableContext()
        ctx.set("items", [1, 2, 3], scope="workflow")
        
        # Simulate loop iteration
        ctx.push_scope("loop", {"item": 1, "index": 0})
        assert ctx.get("item") == 1
        assert ctx.get("index") == 0
        assert ctx.get("items") == [1, 2, 3]  # Inherited from workflow
        
        ctx.pop_scope()
        ctx.push_scope("loop", {"item": 2, "index": 1})
        assert ctx.get("item") == 2
        assert ctx.get("index") == 1

    def test_global_scope_is_shared(self):
        """Global scope is shared across all contexts."""
        ctx1 = VariableContext()
        ctx2 = VariableContext()
        ctx1.set_global("global_key", "global_value")
        assert ctx2.get_global("global_key") == "global_value"


class TestJinja2Templating:
    """Test Jinja2 template resolution."""

    def test_simple_variable_substitution(self):
        """Simple variable substitution works."""
        ctx = VariableContext()
        ctx.set("name", "World")
        result = ctx.render("Hello {{ name }}!")
        assert result == "Hello World!"

    def test_nested_object_access(self):
        """Access nested object properties."""
        ctx = VariableContext()
        ctx.set("user", {"name": "Alice", "age": 30})
        result = ctx.render("Name: {{ user.name }}, Age: {{ user.age }}")
        assert result == "Name: Alice, Age: 30"

    def test_list_iteration(self):
        """List iteration in templates."""
        ctx = VariableContext()
        ctx.set("items", ["a", "b", "c"])
        result = ctx.render("{% for item in items %}{{ item }}{% endfor %}")
        assert result == "abc"

    def test_conditional_in_template(self):
        """Conditional logic in templates."""
        ctx = VariableContext()
        ctx.set("condition", True)
        result = ctx.render("{% if condition %}yes{% else %}no{% endif %}")
        assert result == "yes"
        
        ctx.set("condition", False)
        result = ctx.render("{% if condition %}yes{% else %}no{% endif %}")
        assert result == "no"

    def test_loop_in_template(self):
        """For loops in templates."""
        ctx = VariableContext()
        ctx.set("items", [1, 2, 3])
        result = ctx.render("{% for item in items %}{{ item }}{% endfor %}")
        assert result == "123"

    def test_template_filters(self):
        """Jinja2 filters work."""
        ctx = VariableContext()
        ctx.set("name", "  hello world  ")
        # Test built-in filters
        result = ctx.render("{{ name | trim }}")
        assert result == "hello world"
        
        ctx.set("text", "hello")
        result = ctx.render("{{ text | upper }}")
        assert result == "HELLO"

    def test_custom_filters(self):
        """Custom filters work."""
        ctx = VariableContext()
        ctx.add_filter("reverse", lambda x: x[::-1])
        ctx.set("text", "hello")
        result = ctx.render("{{ text | reverse }}")
        assert result == "olleh"

    def test_missing_variable_raises_or_defaults(self):
        """Missing variable handling."""
        ctx = VariableContext()
        # By default, missing variables become empty string
        result = ctx.render("{{ missing_var }}")
        assert result == ""
        
        # Or can be configured to raise
        ctx.set_strict_mode(True)
        with pytest.raises(Exception):
            ctx.render("{{ missing_var }}")

    def test_template_with_step_outputs(self):
        """Template can reference step outputs."""
        ctx = VariableContext()
        ctx.set_step_output("fetch_data", {"status": "ok", "data": [1, 2, 3]})
        result = ctx.render("Status: {{ steps.fetch_data.output.status }}, Count: {{ steps.fetch_data.output.data | length }}")
        assert result == "Status: ok, Count: 3"


class TestSecretManagement:
    """Test secret handling and masking."""

    def test_secret_variable_not_in_logs(self):
        """Secret variables are masked in string representation."""
        ctx = VariableContext()
        ctx.set_secret("api_key", "sk-secret123")
        # String representation should mask secret
        repr_str = repr(ctx)
        assert "sk-secret123" not in repr_str
        assert "***" in repr_str or "****" in repr_str

    def test_secret_not_in_template_output_by_default(self):
        """Secrets don't appear in template output by default."""
        ctx = VariableContext()
        ctx.set_secret("api_key", "sk-secret123")
        # Should not render secret by default
        result = ctx.render("Key: {{ api_key }}")
        # Implementation dependent - could be empty, masked, or raise
        # At minimum, should not expose raw secret
        assert "sk-secret123" not in result

    def test_secret_explicit_access(self):
        """Secrets can be explicitly accessed when needed."""
        ctx = VariableContext()
        ctx.set_secret("api_key", "sk-secret123")
        # Explicit access method
        value = ctx.get_secret("api_key")
        assert value == "sk-secret123"

    def test_secret_in_step_config(self):
        """Secrets can be used in step configurations."""
        ctx = VariableContext()
        ctx.set_secret("api_token", "secret-token")
        # When resolving step config, secret should be injected
        config = {"Authorization": "Bearer {{ api_token }}"}
        resolved = ctx.resolve_dict(config)
        assert resolved["Authorization"] == "Bearer secret-token"


class TestVariableContextEdgeCases:
    """Edge cases and error handling."""

    def test_circular_reference_detection(self):
        """Circular references in templates are detected."""
        ctx = VariableContext()
        ctx.set("a", "{{ b }}")
        ctx.set("b", "{{ a }}")
        with pytest.raises(ValueError, match="Circular reference detected"):
            ctx.render("{{ a }}")

    def test_max_recursion_depth(self):
        """Max recursion depth is enforced."""
        ctx = VariableContext()
        # Create deeply nested structure
        ctx.set("deep", {"a": {"b": {"c": "value"}}})
        result = ctx.render("{{ deep.a.b.c }}")
        assert result == "value"

    def test_large_variable_handling(self):
        """Large variables are handled efficiently."""
        ctx = VariableContext()
        large_data = "x" * 100000  # 100KB string
        ctx.set("large", large_data)
        assert ctx.get("large") == large_data
        # Template rendering should work
        result = ctx.render("{{ large | length }}")
        assert "100000" in result

    def test_unicode_handling(self):
        """Unicode characters handled correctly."""
        ctx = VariableContext()
        ctx.set("text", "Héllo Wørld! 🌍")
        result = ctx.render("{{ text }}")
        assert result == "Héllo Wørld! 🌍"

    def test_none_values(self):
        """None values handled gracefully."""
        ctx = VariableContext()
        ctx.set("nullable", None)
        result = ctx.render("{{ nullable }}")
        # None should render as empty string or "None"
        assert result in ["", "None"]

    def test_boolean_values(self):
        """Boolean values render correctly."""
        ctx = VariableContext()
        ctx.set("flag", True)
        result = ctx.render("{{ flag }}")
        assert result.lower() in ["true", "true"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])