"""Tests for the tool registry, computer controller and default tools."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from core.tools.computer import ComputerController
from core.tools.defaults import build_default_registry
from core.tools.registry import ToolRegistry


class DummyBackend:
    """Minimal pyautogui-like backend for headless testing."""

    def __init__(self) -> None:
        self.screen_width = 1920
        self.screen_height = 1080
        self.calls: list[tuple[str, dict]] = []

    def size(self) -> tuple[int, int]:
        return self.screen_width, self.screen_height

    def moveTo(self, x: int, y: int, duration: float = 0.0) -> None:
        self.calls.append(("moveTo", {"x": x, "y": y, "duration": duration}))

    def click(self, x: int | None = None, y: int | None = None, button: str = "left", clicks: int = 1, interval: float = 0.0) -> None:
        self.calls.append(("click", {"x": x, "y": y, "button": button, "clicks": clicks, "interval": interval}))

    def scroll(self, amount: int) -> None:
        self.calls.append(("scroll", {"amount": amount}))

    def write(self, text: str, interval: float = 0.0) -> None:
        self.calls.append(("write", {"text": text, "interval": interval}))

    def press(self, key: str) -> None:
        self.calls.append(("press", {"key": key}))

    def hotkey(self, *keys: str) -> None:
        self.calls.append(("hotkey", {"keys": list(keys)}))

    def screenshot(self, path: str) -> None:
        self.calls.append(("screenshot", {"path": path}))
        # Actually create the file for the test
        Path(path).write_bytes(b"fake png data")


class TestToolRegistry:
    """Tool registration and execution."""

    def test_register_and_execute(self) -> None:
        registry = ToolRegistry()

        def greet(name: str) -> str:
            return f"Hola, {name}!"

        registry.register("greet", "Saluda a alguien", greet)
        assert "greet" in registry
        assert registry.execute("greet", {"name": "Diego"}) == "Hola, Diego!"

    def test_duplicate_raises(self) -> None:
        registry = ToolRegistry()
        registry.register("greet", "desc", lambda: "x")
        with pytest.raises(ValueError, match="already registered"):
            registry.register("greet", "desc2", lambda: "y")

    def test_missing_tool_raises(self) -> None:
        registry = ToolRegistry()
        with pytest.raises(KeyError, match="Unknown tool 'missing'"):
            registry.execute("missing", {})

    def test_describe(self) -> None:
        registry = ToolRegistry()
        registry.register("a", "A", lambda: "")
        registry.register("b", "B", lambda: "")
        desc = registry.describe()
        assert "- a: A" in desc
        assert "- b: B" in desc


class TestComputerController:
    """High-level mouse, keyboard and app actions."""

    def test_move_mouse_clamped(self) -> None:
        backend = DummyBackend()
        ctrl = ComputerController(backend)

        # Normal move
        ctrl.move_mouse(100, 100, 0.1)
        assert backend.calls[-1] == ("moveTo", {"x": 100, "y": 100, "duration": 0.1})

        # Beyond screen edges
        ctrl.move_mouse(-500, 9999, 0.0)
        assert backend.calls[-1] == ("moveTo", {"x": 0, "y": 1079, "duration": 0.0})

    def test_click(self) -> None:
        backend = DummyBackend()
        ctrl = ComputerController(backend)

        ctrl.click(x=100, y=200, button="right", clicks=2)
        # moveTo is called first with coordinates
        assert backend.calls[-2] == ("moveTo", {"x": 100, "y": 200, "duration": 0.15})
        # then click without coordinates
        assert backend.calls[-1] == ("click", {"x": None, "y": None, "button": "right", "clicks": 2, "interval": 0.12})

    def test_click_validation(self) -> None:
        backend = DummyBackend()
        ctrl = ComputerController(backend)

        # The validation happens in ComputerController.click, which validates button
        with pytest.raises(ValueError, match="button must be left, right or middle"):
            ctrl.click(button="invalid")

    def test_type_text(self) -> None:
        backend = DummyBackend()
        ctrl = ComputerController(backend)

        ctrl.type_text("hola\nmundo", interval=0.01)
        assert backend.calls[0] == ("write", {"text": "hola", "interval": 0.01})
        assert backend.calls[1] == ("press", {"key": "enter"})
        assert backend.calls[2] == ("write", {"text": "mundo", "interval": 0.01})

    def test_type_text_too_long(self) -> None:
        backend = DummyBackend()
        ctrl = ComputerController(backend)

        with pytest.raises(ValueError, match="limited to"):
            ctrl.type_text("x" * 3000)

    def test_press_keys(self) -> None:
        backend = DummyBackend()
        ctrl = ComputerController(backend)

        ctrl.press_keys("ctrl+s")
        assert backend.calls[-1] == ("hotkey", {"keys": ["ctrl", "s"]})

        ctrl.press_keys(["alt", "tab"])
        assert backend.calls[-1] == ("hotkey", {"keys": ["alt", "tab"]})

    def test_press_keys_validation(self) -> None:
        backend = DummyBackend()
        ctrl = ComputerController(backend)

        with pytest.raises(ValueError, match="unsupported key"):
            ctrl.press_keys("ctrl+shift+del!")

    def test_screenshot(self) -> None:
        backend = DummyBackend()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "shot.png"
            ctrl = ComputerController(backend, screenshot_dir=Path(tmp))
            result = ctrl.screenshot(str(path))

            assert path.exists()
            assert "Guardé una captura" in result


class DummyAwareness:
    """Minimal AwarenessStore stub for tool testing."""

    def __init__(self) -> None:
        self._notes: list[str] = []
        self._sessions: list[dict] = []

    @property
    def latest(self):
        class FakeLatest:
            software = ()
            recent_files = ()
        return FakeLatest()

    @property
    def is_first_run(self) -> bool:
        return False

    def changes(self):
        class FakeChanges:
            has_changes = False
            new_software = ()
            removed_software = ()
            new_files = ()
            disk_free_delta = 0
        return FakeChanges()

    def record_task(self, query: str, response: str, session_id: str | None = None) -> None:
        self._sessions.append({"query": query, "response": response, "session_id": session_id})

    def recent_tasks(self, limit: int = 8):
        return self._sessions[-limit:]

    def remember(self, text: str) -> None:
        self._notes.append(text)

    def notes(self, limit: int = 20):
        return [{"at": "now", "text": n} for n in self._notes[-limit:]]

    def last_session(self):
        return None


class TestDefaultTools:
    """Functional tools wired in the registry."""

    def test_system_status(self) -> None:
        backend = DummyBackend()
        ctrl = ComputerController(backend)
        awareness = DummyAwareness()
        registry = build_default_registry(controller=ctrl, awareness=awareness, enable_control=True)

        result = registry.execute("system_status", {})
        assert "CPU" in result
        assert "RAM" in result
        assert "Disco" in result

    def test_recent_files(self) -> None:
        backend = DummyBackend()
        ctrl = ComputerController(backend)
        awareness = DummyAwareness()
        registry = build_default_registry(controller=ctrl, awareness=awareness, enable_control=True)

        result = registry.execute("recent_files", {"days": 7, "limit": 5})
        assert "No encontré" in result or result.startswith("- ")

    def test_remember_and_recall(self) -> None:
        backend = DummyBackend()
        ctrl = ComputerController(backend)
        awareness = DummyAwareness()
        registry = build_default_registry(controller=ctrl, awareness=awareness, enable_control=True)

        assert registry.execute("remember", {"text": "prueba 123"}) == "Lo recordaré."
        notes = registry.execute("recall_notes", {})
        assert "prueba 123" in notes

    def test_open_url_validation(self) -> None:
        backend = DummyBackend()
        ctrl = ComputerController(backend)
        awareness = DummyAwareness()
        registry = build_default_registry(controller=ctrl, awareness=awareness, enable_control=True)

        with pytest.raises(ValueError, match="only http and https"):
            registry.execute("open_url", {"url": "ftp://example.com"})

    def test_search_files(self) -> None:
        backend = DummyBackend()
        ctrl = ComputerController(backend)
        awareness = DummyAwareness()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.txt").write_text("x")
            (root / "b.py").write_text("y")
            registry = build_default_registry(controller=ctrl, awareness=awareness, enable_control=True)

            result = registry.execute("search_files", {"pattern": "*.txt", "root": str(root)})
            assert "a.txt" in result
            assert "b.py" not in result

    def test_control_tools_optional(self) -> None:
        backend = DummyBackend()
        ctrl = ComputerController(backend)
        awareness = DummyAwareness()

        registry = build_default_registry(controller=ctrl, awareness=awareness, enable_control=False)
        assert "move_mouse" not in registry
        assert "click" not in registry
        assert "type_text" not in registry

        registry2 = build_default_registry(controller=ctrl, awareness=awareness, enable_control=True)
        assert "move_mouse" in registry2
        assert "click" in registry2
        assert "type_text" in registry2

    def test_generate_plugin(self) -> None:
        backend = DummyBackend()
        ctrl = ComputerController(backend)
        awareness = DummyAwareness()
        with TemporaryDirectory() as tmp:
            registry = build_default_registry(
                controller=ctrl, awareness=awareness, enable_control=True, project_root=Path(tmp)
            )
            code = """
from plugins.base_plugin import BasePlugin, PluginResult

class TestPlugin(BasePlugin):
    name = "test"
    description = "test"
    triggers = ("test",)
    def execute(self, query: str) -> PluginResult:
        return PluginResult("test", True, "ok")
"""
            result = registry.execute("generate_plugin", {"name": "test_plugin", "code": code})
            assert "Guardé un plugin candidato" in result
            assert "test_plugin.py" in result