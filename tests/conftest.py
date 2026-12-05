"""Pytest configuration for workflow tests."""

import pytest

from core.workflow.variables import _GlobalScope


@pytest.fixture(autouse=True)
def clear_global_scope():
    """Clear global scope before each test to prevent pollution."""
    _GlobalScope.clear()
    yield
    _GlobalScope.clear()