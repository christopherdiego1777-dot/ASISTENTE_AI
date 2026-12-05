"""Pytest configuration for workflow tests - ensures clean global scope."""

import pytest

from core.workflow.variables import _GlobalScope


@pytest.fixture(autouse=True)
def clear_global_scope_workflow():
    """Clear global scope before each workflow test to prevent pollution."""
    _GlobalScope.clear()
    yield
    _GlobalScope.clear()