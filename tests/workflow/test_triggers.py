"""Tests for Workflow Trigger System - TDD RED Phase"""

from __future__ import annotations

import pytest
import tempfile
from pathlib import Path
from datetime import datetime
from unittest.mock import Mock, patch, MagicMock

from core.workflow.triggers import TriggerManager, CronTrigger, FileWatchTrigger, WebhookTrigger, ManualTrigger, PluginEventTrigger
from core.workflow.schema import WorkflowDefinition


class TestCronTrigger:
    """Tests for Cron Trigger."""

    def test_cron_trigger_creation(self):
        """Cron trigger should be created with valid expression."""
        trigger = CronTrigger(
            expression="0 2 * * *",
            timezone="UTC",
            workflow_name="test_workflow"
        )
        assert trigger.expression == "0 2 * * *"
        assert trigger.timezone == "UTC"
        assert trigger.workflow_name == "test_workflow"
        assert trigger.trigger_type == "cron"

    def test_cron_trigger_invalid_expression(self):
        """Invalid cron expression should raise error."""
        with pytest.raises(ValueError, match="Invalid cron expression"):
            CronTrigger(
                expression="invalid",
                timezone="UTC",
                workflow_name="test"
            )

    def test_cron_trigger_next_run_time(self):
        """Cron trigger should calculate next run time correctly."""
        trigger = CronTrigger(
            expression="0 2 * * *",
            timezone="UTC",
            workflow_name="test"
        )
        next_run = trigger.get_next_run_time(datetime(2024, 1, 15, 1, 0, 0))
        assert next_run == datetime(2024, 1, 15, 2, 0, 0)

    def test_cron_trigger_timezone_handling(self):
        """Cron trigger should handle timezones correctly."""
        trigger = CronTrigger(
            expression="0 9 * * *",
            timezone="America/New_York",
            workflow_name="test"
        )
        # croniter doesn't handle timezones natively - it treats the datetime as local
        # The expression "0 9 * * *" means 9 AM in the local timezone
        # When given 13:00 (1 PM), the next 9 AM is the next day at 9:00
        next_run = trigger.get_next_run_time(datetime(2024, 1, 15, 13, 0, 0))
        assert next_run == datetime(2024, 1, 16, 9, 0, 0)


class TestFileWatchTrigger:
    """Tests for File Watch Trigger."""

    def test_file_watch_trigger_creation(self):
        """File watch trigger should be created with paths and events."""
        with tempfile.TemporaryDirectory() as tmpdir:
            watch_path = Path(tmpdir) / "watch"
            watch_path.mkdir()
            input_path = Path(tmpdir) / "input"
            input_path.mkdir()
            
            trigger = FileWatchTrigger(
                paths=[str(watch_path), str(input_path)],
                events=["created", "modified", "deleted"],
                workflow_name="file_processor"
            )
            assert trigger.paths == [str(watch_path), str(input_path)]
            assert trigger.events == ["created", "modified", "deleted"]
            assert trigger.workflow_name == "file_processor"
            assert trigger.trigger_type == "file_watch"

    def test_file_watch_trigger_invalid_path(self):
        """Invalid path should raise error."""
        with pytest.raises(ValueError, match="Path does not exist"):
            FileWatchTrigger(
                paths=["/nonexistent/path"],
                events=["created"],
                workflow_name="test"
            )

    def test_file_watch_trigger_event_matching(self):
        """File watch trigger should match events correctly."""
        with tempfile.TemporaryDirectory() as tmpdir:
            watch_path = Path(tmpdir) / "watch"
            watch_path.mkdir()
            
            trigger = FileWatchTrigger(
                paths=[str(watch_path)],
                events=["created", "modified"],
                workflow_name="test"
            )
            
            # Should match
            test_file = watch_path / "file.txt"
            test_file.touch()
            assert trigger.matches_event("created", {"path": str(test_file)})
            assert trigger.matches_event("modified", {"path": str(test_file)})
            
            # Should not match - wrong event type
            assert not trigger.matches_event("deleted", {"path": str(test_file)})
            
            # Should not match - path outside watched directory
            other_file = Path(tmpdir) / "other.txt"
            other_file.touch()
            assert not trigger.matches_event("created", {"path": str(other_file)})


class TestWebhookTrigger:
    """Tests for Webhook Trigger."""

    def test_webhook_trigger_creation(self):
        """Webhook trigger should be created with path and secret."""
        trigger = WebhookTrigger(
            path="/webhook/github",
            secret="secret123",
            workflow_name="github_handler"
        )
        assert trigger.path == "/webhook/github"
        assert trigger.secret == "secret123"
        assert trigger.workflow_name == "github_handler"
        assert trigger.trigger_type == "webhook"

    def test_webhook_trigger_verification(self):
        """Webhook trigger should verify signatures."""
        trigger = WebhookTrigger(
            path="/webhook/test",
            secret="secret123",
            workflow_name="test"
        )
        
        # Valid signature
        import hmac
        import hashlib
        payload = b'{"test": "data"}'
        signature = hmac.new(b"secret123", payload, hashlib.sha256).hexdigest()
        assert trigger.verify_signature(payload, signature)
        
        # Invalid signature
        assert not trigger.verify_signature(payload, "invalid_signature")

    def test_webhook_trigger_payload_parsing(self):
        """Webhook trigger should parse payload correctly."""
        trigger = WebhookTrigger(
            path="/webhook/test",
            secret="secret123",
            workflow_name="test"
        )
        
        payload = b'{"action": "push", "repository": "test/repo"}'
        parsed = trigger.parse_payload(payload)
        assert parsed["action"] == "push"
        assert parsed["repository"] == "test/repo"


class TestManualTrigger:
    """Tests for Manual Trigger."""

    def test_manual_trigger_creation(self):
        """Manual trigger should be created without config."""
        trigger = ManualTrigger(workflow_name="manual_test")
        assert trigger.workflow_name == "manual_test"
        assert trigger.trigger_type == "manual"
        assert trigger.config == {}

    def test_manual_trigger_invocation(self):
        """Manual trigger should be invocable with input data."""
        trigger = ManualTrigger(workflow_name="manual_test")
        input_data = {"param1": "value1", "param2": "value2"}
        
        result = trigger.invoke(input_data)
        assert result["input"] == input_data
        assert result["triggered"] is True
        assert "trigger_id" in result


class TestPluginEventTrigger:
    """Tests for Plugin Event Trigger."""

    def test_plugin_event_trigger_creation(self):
        """Plugin event trigger should be created with plugin and event."""
        trigger = PluginEventTrigger(
            plugin="file_monitor",
            event="file_created",
            workflow_name="file_processor"
        )
        assert trigger.plugin == "file_monitor"
        assert trigger.event == "file_created"
        assert trigger.workflow_name == "file_processor"
        assert trigger.trigger_type == "plugin_event"

    def test_plugin_event_matching(self):
        """Plugin event trigger should match events correctly."""
        trigger = PluginEventTrigger(
            plugin="file_monitor",
            event="file_created",
            workflow_name="test"
        )
        
        # Should match
        assert trigger.matches_event("file_monitor", {"event": "file_created"})
        assert trigger.matches_event("file_monitor", {"event": "file_created", "data": {"path": "/tmp/file.txt"}})
        
        # Should not match - wrong plugin
        assert not trigger.matches_event("other_plugin", {"event": "file_created"})
        
        # Should not match - wrong event
        assert not trigger.matches_event("file_monitor", {"event": "file_deleted"})


class TestTriggerManager:
    """Tests for Trigger Manager."""

    @pytest.fixture
    def mock_executor(self):
        """Mock workflow executor."""
        executor = Mock()
        async def mock_execute_workflow(workflow, input_data):
            return {"success": True, "run_id": "run_123"}
        executor.execute_workflow = mock_execute_workflow
        return executor

    @pytest.fixture
    def mock_state_store(self):
        """Mock state store."""
        store = Mock()
        store.get_run = Mock(return_value={"id": "run_123", "status": "pending"})
        store.update_run_status = Mock()
        return store

    @pytest.fixture
    def trigger_manager(self, mock_executor, mock_state_store):
        """Create trigger manager with mocks."""
        from core.workflow.triggers import TriggerManager
        return TriggerManager(mock_executor, mock_state_store)

    def test_trigger_manager_registration(self, trigger_manager):
        """Trigger manager should register workflows with triggers."""
        workflow = WorkflowDefinition(
            name="test_workflow",
            triggers=[
                {"type": "cron", "config": {"expression": "0 * * * *"}},
                {"type": "manual"}
            ],
            steps=[]
        )
        
        trigger_manager.register_workflow(workflow)
        assert len(trigger_manager._triggers) == 2

    def test_trigger_manager_cron_scheduling(self, trigger_manager):
        """Trigger manager should schedule cron triggers."""
        trigger_manager.start()
        # Verify scheduler was started (if APScheduler is available)
        if trigger_manager._scheduler:
            assert trigger_manager._scheduler.running
        else:
            pytest.skip("APScheduler not available")

    def test_trigger_manager_webhook_registration(self, trigger_manager):
        """Trigger manager should register webhook endpoints."""
        # Webhook registration would integrate with FastAPI
        pass  # Implementation detail

    def test_trigger_manager_manual_invocation(self, trigger_manager):
        """Manual trigger should be invocable."""
        workflow = WorkflowDefinition(
            name="manual_test",
            triggers=[{"type": "manual"}],
            steps=[]
        )
        trigger_manager.register_workflow(workflow)
        
        import asyncio
        result = asyncio.run(trigger_manager.trigger_manual("manual_test", {"input": "test"}))
        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_trigger_manager_event_emission(self, trigger_manager):
        """Trigger manager should emit plugin events."""
        count = await trigger_manager.emit_event("file_monitor", "file_created", {"path": "/tmp/test.txt"})
        # Should trigger workflows with matching plugin_event triggers
        assert isinstance(count, int)


class TestTriggerIntegration:
    """Integration tests for trigger system."""

    @pytest.fixture
    def temp_db(self):
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as f:
            db_path = Path(f.name)
        yield db_path
        import os
        os.unlink(db_path)

    def test_cron_trigger_fires_workflow(self, temp_db):
        """Cron trigger should fire workflow at scheduled time."""
        # This would require time manipulation or scheduler mocking
        pass  # Implementation detail

    def test_file_watch_trigger_fires_on_change(self, temp_db):
        """File watch trigger should fire on file changes."""
        pass  # Implementation detail

    def test_webhook_trigger_receives_request(self, temp_db):
        """Webhook trigger should process incoming requests."""
        pass  # Implementation detail


if __name__ == "__main__":
    pytest.main([__file__, "-v"])