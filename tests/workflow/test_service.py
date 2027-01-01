"""Tests for workflows started by real triggers and by the assistant."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import main
import pytest

from core.config import Settings
from core.plugin_manager import PluginManager
from core.workflow import WorkflowDefinition, WorkflowService
from core.workflow.triggers import CronTrigger, TriggerManager
from plugins.app_launcher import AppLauncherPlugin

STEP = """
steps:
  - id: note
    type: "set_variable"
    config: {name: "note", value: "{{ variables.event_type }}"}
"""


def wait_for(condition: Callable[[], object], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "the workflow did not run in time"
        time.sleep(0.02)


class Harness:
    def __init__(self, root: Path) -> None:
        self.directory = root / "workflows"
        self.directory.mkdir()
        self.service = WorkflowService(self.directory, root / "data" / "workflows.db")

    def add(self, name: str, text: str) -> None:
        (self.directory / name).write_text('version: "1.0"\n' + text, encoding="utf-8")

    def runs(self, status: str | None = None) -> list[dict]:
        store = self.service._manager.state_store
        return [store.get_run(row["id"]) for row in store.list_runs(status=status)]


@pytest.fixture
def harness(tmp_path: Path) -> Iterator[Harness]:
    harness = Harness(tmp_path)
    yield harness
    harness.service.stop()


def test_schedule_starts_its_workflow(harness: Harness) -> None:
    # The sixth field of croniter expressions is the second.
    harness.add(
        "a.yaml", 'name: "tick"\ntriggers: [{type: cron, config: {expression: "* * * * * *"}}]' + STEP
    )
    assert harness.service.load() == 1
    harness.service.start()

    wait_for(lambda: harness.runs("completed"))
    assert harness.runs()[0]["workflow_name"] == "tick"


@pytest.mark.parametrize("watch_single_file", [False, True])
def test_file_change_starts_its_workflow_once(harness: Harness, tmp_path: Path, watch_single_file: bool) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    target = inbox / "report.txt"
    if watch_single_file:
        target.write_text("old")
    watched = (target if watch_single_file else inbox).as_posix()
    harness.add("a.yaml", f'name: "inbox"\ntriggers: [{{type: file_watch, config: {{paths: ["{watched}"]}}}}]' + STEP)
    assert harness.service.load() == 1
    harness.service.start()

    (inbox / "other.tmp").mkdir()
    target.write_text("one")
    wait_for(lambda: [run for run in harness.runs("completed") if Path(run["variables"]["path"]) == target])
    time.sleep(0.7)  # longer than the settle time, so a duplicated run would show up

    events = [run["variables"]["note"] for run in harness.runs() if Path(run["variables"]["path"]) == target]
    assert events == ["modified" if watch_single_file else "created"]
    if watch_single_file:
        assert len(harness.runs()) == 1


def test_moved_file_reports_its_destination(harness: Harness, tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "a.txt").write_text("x")
    config = f'{{paths: ["{inbox.as_posix()}"], events: ["moved"]}}'
    harness.add("a.yaml", f'name: "moves"\ntriggers: [{{type: file_watch, config: {config}}}]' + STEP)
    harness.service.load()
    harness.service.start()

    (inbox / "a.txt").rename(inbox / "b.txt")

    wait_for(lambda: harness.runs("completed"))
    assert Path(harness.runs()[0]["variables"]["path"]) == inbox / "b.txt"


def test_weekday_one_is_monday() -> None:
    manager = TriggerManager(Mock(), Mock())
    manager.register_workflow(
        WorkflowDefinition(
            name="weekly",
            triggers=[{"type": "cron", "config": {"expression": "0 9 * * 1", "timezone": "America/Mexico_City"}}],
        )
    )
    manager.start()
    try:
        job = manager._scheduler.get_jobs()[0]
        assert job.next_run_time.weekday() == 0
        assert job.next_run_time.hour == 9
        assert job.next_run_time.utcoffset() == datetime.now(ZoneInfo("America/Mexico_City")).utcoffset()
    finally:
        manager.stop()


def test_unknown_timezone_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unknown timezone"):
        CronTrigger(expression="0 9 * * *", timezone="Mars/Base")


def test_invalid_files_do_not_block_the_rest(harness: Harness) -> None:
    harness.add("a.yaml", "name: [")
    harness.add("b.yaml", 'name: "x"\ntriggers: [{type: file_watch, config: {paths: ["/no/such/dir"]}}]' + STEP)
    harness.add("c.yml", 'name: "good"' + STEP)
    harness.add("d.yml", 'name: "good"' + STEP)

    assert harness.service.load() == 1
    assert harness.service.names == ("good",)


def test_stop_cancels_running_workflows(harness: Harness) -> None:
    harness.add(
        "a.yaml",
        'name: "slow"\ntriggers: [{type: manual}]\nsteps: [{id: nap, type: wait, config: {duration: 60}}]',
    )
    harness.service.load()

    assert harness.service.run("slow", timeout=0.3) is None
    harness.service.stop()

    assert harness.runs()[0]["status"] == "cancelled"


class TestAssistant:
    @pytest.fixture
    def assistant(self, harness: Harness) -> main.Assistant:
        harness.add("a.yaml", 'name: "Informe_Díario"\ntriggers: [{type: manual}]' + STEP)
        harness.add("b.yaml", 'name: "scheduled"' + STEP)
        harness.add(
            "c.yaml", 'name: "broken"\ntriggers: [{type: manual}]\nsteps: [{id: bad, type: set_variable}]'
        )
        harness.service.load()
        plugins = PluginManager(())
        plugins.register(AppLauncherPlugin())
        store = Mock()
        return main.Assistant(Settings(_env_file=None), plugins, Mock(), store, workflows=harness.service)

    def test_lists_and_runs_workflows(self, assistant: main.Assistant, harness: Harness) -> None:
        assert "Informe_Díario" in assistant.respond("Lista los flujos")
        assert "terminó bien" in assistant.respond("Ejecuta el flujo informe diario.")
        assert harness.runs()[0]["workflow_name"] == "Informe_Díario"

    def test_reports_problems(self, assistant: main.Assistant) -> None:
        assert "No encontré" in assistant.respond("ejecuta el flujo nada")
        assert "falló: No manual trigger" in assistant.respond("run workflow scheduled")
        assert "falló: Missing variable name" in assistant.respond("ejecuta el flujo broken")


def test_main_runs_a_workflow_from_the_command_line(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = tmp_path / "workflows"
    directory.mkdir()
    (directory / "a.yaml").write_text('version: "1.0"\nname: "hola"\ntriggers: [{type: manual}]' + STEP)
    settings = Settings(
        _env_file=None,
        workflows_dir=directory,
        data_dir=tmp_path / "data",
        log_dir=tmp_path / "logs",
        awareness_enabled=False,
        awareness_track_activity=False,
        agent_enabled=False,
    )
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main, "setup_logging", lambda *_: None)
    monkeypatch.setattr(main, "install_signal_handlers", lambda *_: None)
    monkeypatch.setattr(main, "ConversationStore", Mock())

    assert main.main(["--once", "ejecuta el flujo hola", "--no-voice"]) == 0

    assert "El flujo 'hola' terminó bien." in capsys.readouterr().out
