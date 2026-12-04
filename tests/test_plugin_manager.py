"""Unit tests for plugin discovery, matching and failure isolation."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import ClassVar

import pytest

from core.plugin_manager import PluginManager
from plugins.app_launcher import AppLauncherPlugin
from plugins.base_plugin import BasePlugin, PluginResult
from plugins.system_monitor import SystemMonitorPlugin

PLUGINS_DIR = Path(__file__).resolve().parents[1] / "plugins"


class StaticPlugin(BasePlugin):
    name: ClassVar[str] = "static"
    description: ClassVar[str] = "Returns a fixed response."
    triggers: ClassVar[tuple[str, ...]] = ("static",)

    def execute(self, query: str) -> PluginResult:
        return PluginResult(self.name, True, "static response")


class FailingPlugin(BasePlugin):
    name: ClassVar[str] = "failing"
    description: ClassVar[str] = "Raises during execution."
    triggers: ClassVar[tuple[str, ...]] = ("fail",)

    def execute(self, query: str) -> PluginResult:
        raise RuntimeError("deliberate failure")


class LowPriorityPlugin(BasePlugin):
    name: ClassVar[str] = "low_priority"
    description: ClassVar[str] = "Lower precedence handler."
    triggers: ClassVar[tuple[str, ...]] = ("status",)
    priority: ClassVar[int] = 100

    def execute(self, query: str) -> PluginResult:
        return PluginResult(self.name, True, "low")


class HighPriorityPlugin(BasePlugin):
    name: ClassVar[str] = "high_priority"
    description: ClassVar[str] = "Higher precedence handler."
    triggers: ClassVar[tuple[str, ...]] = ("status",)
    priority: ClassVar[int] = 10

    def execute(self, query: str) -> PluginResult:
        return PluginResult(self.name, True, "high")


class DuplicatePlugin(BasePlugin):
    name: ClassVar[str] = "duplicate"
    description: ClassVar[str] = "Duplicate name used twice."
    triggers: ClassVar[tuple[str, ...]] = ("duplicate",)

    def execute(self, query: str) -> PluginResult:
        return PluginResult(self.name, True, "duplicate")


def test_builtin_plugins_are_discovered() -> None:
    manager = PluginManager((PLUGINS_DIR,))

    assert manager.discover() == 2
    assert {plugin.name for plugin in manager.plugins} == {"app_launcher", "system_monitor"}


def test_plugins_are_discovered_from_custom_directory(tmp_path: Path) -> None:
    module_path = tmp_path / "custom_plugin.py"
    module_path.write_text(
        "from plugins.base_plugin import BasePlugin, PluginResult\n\n"
        "class CustomPlugin(BasePlugin):\n"
        '    name = "custom"\n'
        '    description = "Custom plugin."\n'
        '    triggers = ("custom",)\n'
        "\n"
        "    def execute(self, query: str) -> PluginResult:\n"
        '        return PluginResult(self.name, True, "custom response")\n',
        encoding="utf-8",
    )
    manager = PluginManager((tmp_path,))

    assert manager.discover() == 1
    result = manager.execute("custom request")

    assert result is not None
    assert result.success is True
    assert result.message == "custom response"


def test_resolution_prefers_matching_plugin() -> None:
    manager = PluginManager((PLUGINS_DIR,))
    manager.discover()

    monitor = manager.resolve("cpu usage")
    launcher = manager.resolve("abrir calculadora")

    assert monitor is not None
    assert monitor.name == "system_monitor"
    assert launcher is not None
    assert launcher.name == "app_launcher"


def test_open_source_question_is_not_routed() -> None:
    manager = PluginManager((PLUGINS_DIR,))
    manager.discover()

    assert manager.resolve("what is open source") is None
    assert manager.execute("what is open source") is None


def test_unknown_query_is_not_routed() -> None:
    manager = PluginManager((PLUGINS_DIR,))
    manager.discover()

    assert manager.resolve("explain dependency injection") is None


def test_app_launcher_avoids_false_positives() -> None:
    launcher = AppLauncherPlugin()

    assert launcher.match_score("open calculator") == 200
    assert launcher.match_score("open") == 150
    assert launcher.match_score("what is open source") == 0
    assert launcher.match_score("explain open standards") == 0
    assert launcher.match_score("calculadora") > 0


def test_system_monitor_match_score_uses_word_boundaries() -> None:
    monitor = SystemMonitorPlugin()

    assert monitor.match_score("cpu usage") == len("cpu")
    assert monitor.match_score("how much ram is free") == len("ram")
    assert monitor.match_score("scpu") == 0
    assert monitor.matches("show disk usage") is True


def test_resolution_prefers_lower_priority_value() -> None:
    high_priority = HighPriorityPlugin()
    manager = PluginManager(())
    manager.register(LowPriorityPlugin())
    manager.register(high_priority)

    resolved = manager.resolve("status overview")

    assert resolved is high_priority
    assert manager.plugins[0] is high_priority


def test_plugin_exceptions_are_isolated(caplog: pytest.LogCaptureFixture) -> None:
    manager = PluginManager(())
    manager.register(FailingPlugin())

    with caplog.at_level(logging.ERROR):
        result = manager.execute("fail now")

    assert result is not None
    assert result.success is False
    assert result.plugin == "failing"
    assert "could not complete" in result.message
    assert "unexpected error" in caplog.text


def test_duplicate_names_are_rejected(caplog: pytest.LogCaptureFixture) -> None:
    manager = PluginManager(())
    manager.register(DuplicatePlugin())

    with caplog.at_level(logging.WARNING):
        accepted = manager.register(DuplicatePlugin())

    assert accepted is False
    assert len(manager.plugins) == 1
    assert "already registered" in caplog.text


def test_registered_plugin_executes_through_manager() -> None:
    manager = PluginManager(())
    manager.register(StaticPlugin())

    result = manager.execute("static request")

    assert result is not None
    assert result.plugin == "static"
    assert result.message == "static response"
