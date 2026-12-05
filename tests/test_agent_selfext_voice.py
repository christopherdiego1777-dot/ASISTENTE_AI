"""Tests for the autonomous agent, self-extension and voice engine."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from core.agent import ToolAgent, parse_action
from core.self_extension import validate_plugin_source, write_candidate
from core.tools.computer import ComputerController
from core.tools.registry import ToolRegistry
from core.voice_engine import prepare_speech, voice_for_language


class TestParseAction:
    """Extract structured tool calls from model output."""

    def test_valid_json_object(self) -> None:
        raw = '{"thought": "need to move", "action": "move_mouse", "args": {"x": 100, "y": 200}}'
        action = parse_action(raw)
        assert action is not None
        assert action.thought == "need to move"
        assert action.action == "move_mouse"
        assert action.args == {"x": 100, "y": 200}

    def test_json_with_code_fence(self) -> None:
        raw = '```json\n{"thought": "x", "action": "click", "args": {}}\n```'
        action = parse_action(raw)
        assert action is not None
        assert action.action == "click"

    def test_finish_with_answer(self) -> None:
        raw = '{"thought": "done", "action": "finish", "answer": "Listo."}'
        action = parse_action(raw)
        assert action is not None
        assert action.action == "finish"
        assert action.args["answer"] == "Listo."

    def test_missing_action_returns_none(self) -> None:
        raw = '{"thought": "x", "args": {}}'
        assert parse_action(raw) is None

    def test_non_json_returns_none(self) -> None:
        assert parse_action("just text") is None
        assert parse_action("") is None
        assert parse_action(None) is None  # type: ignore[arg-type]

    def test_trailing_text_ignored(self) -> None:
        raw = 'prefix {"action": "move_mouse", "args": {"x": 1, "y": 2}} suffix'
        action = parse_action(raw)
        assert action is not None
        assert action.action == "move_mouse"


class DummyLLM:
    """Controllable fake LLM for agent tests."""

    def __init__(self, responses: list[str]) -> None:
        self.responses = responses
        self.calls: list[list] = []
        self.is_configured = True
        self._call_count = 0

    def chat(self, messages: list, temperature: float = 0.0) -> str:
        self.calls.append(messages)
        self._call_count += 1
        if not self.responses:
            # After all scripted responses, return a plain summary text
            return "No pude completar la tarea en el número de pasos permitidos."
        return self.responses.pop(0)

    def stream_complete_sync(self, *args, **kwargs):
        raise NotImplementedError


class TestToolAgent:
    """Plan → act → observe → retry loop."""

    def test_successful_single_step(self) -> None:
        ComputerController()
        registry = ToolRegistry()

        def greet(name: str) -> str:
            return f"Hola, {name}!"

        registry.register("greet", "Saluda", greet)

        llm = DummyLLM([
            '{"thought": "saludar", "action": "greet", "args": {"name": "Diego"}}',
            '{"thought": "hecho", "action": "finish", "args": {"answer": "Hola, Diego!"}}',
        ])

        agent = ToolAgent(llm, registry, max_steps=3)
        result = agent.run("saluda a Diego")

        assert result.success is True
        assert result.answer == "Hola, Diego!"
        assert len(result.steps) == 1
        assert result.steps[0].action == "greet"
        assert result.steps[0].ok is True

    def test_retry_on_tool_error(self) -> None:
        ComputerController()
        registry = ToolRegistry()

        def fail_once(query: str) -> str:
            raise ValueError("fallo")

        registry.register("fail", "Falla", fail_once)

        def succeed(query: str) -> str:
            return "ok"

        registry.register("succeed", "Éxito", succeed)

        llm = DummyLLM([
            '{"thought": "intento fallar", "action": "fail", "args": {"query": "x"}}',
            '{"thought": "reintento con succeed", "action": "succeed", "args": {"query": "y"}}',
            '{"thought": "listo", "action": "finish", "args": {"answer": "ok"}}',
        ])

        agent = ToolAgent(llm, registry, max_steps=3)
        result = agent.run("hazlo")

        assert result.success is True
        assert len(result.steps) == 2
        assert result.steps[0].action == "fail"
        assert result.steps[0].ok is False
        assert "ERROR" in result.steps[0].observation
        assert result.steps[1].action == "succeed"
        assert result.steps[1].ok is True

    def test_exhausts_steps_then_summarizes(self) -> None:
        ComputerController()
        registry = ToolRegistry()

        def loop(_x: int) -> str:
            return "mas"

        registry.register("loop", "Bucle", loop)

        llm = DummyLLM([
            '{"thought": "paso 1", "action": "loop", "args": {"x": 1}}',
            '{"thought": "paso 2", "action": "loop", "args": {"x": 2}}',
            '{"thought": "paso 3", "action": "loop", "args": {"x": 3}}',
            '{"thought": "paso 4", "action": "loop", "args": {"x": 4}}',
            '{"thought": "paso 5", "action": "loop", "args": {"x": 5}}',
            '{"thought": "paso 6", "action": "loop", "args": {"x": 6}}',
        ])

        agent = ToolAgent(llm, registry, max_steps=6)
        result = agent.run("bucle infinito")

        assert result.success is False
        assert len(result.steps) == 6
        assert "Me quedé" in result.answer or "no pude" in result.answer.lower()

    def test_invalid_format_retries(self) -> None:
        ComputerController()
        registry = ToolRegistry()

        def done() -> str:
            return "hecho"

        registry.register("done", "Termina", done)

        llm = DummyLLM([
            "texto sin json",
            '{"thought": "ahora json", "action": "done", "args": {}}',
            '{"thought": "fin", "action": "finish", "args": {"answer": "ok"}}',
        ])

        agent = ToolAgent(llm, registry, max_steps=3)
        result = agent.run("hazlo")

        assert result.success is True
        # One extra call for the correction message
        assert len(llm.calls) >= 2


class TestSelfExtension:
    """Validate and store self-generated plugins without executing them."""

    def test_valid_plugin_passes(self) -> None:
        source = """
from plugins.base_plugin import BasePlugin, PluginResult

class MiPlugin(BasePlugin):
    name = "mi_plugin"
    description = "Prueba"
    triggers = ("prueba",)

    def execute(self, query: str) -> PluginResult:
        return PluginResult("mi_plugin", True, "ok")
"""
        errors = validate_plugin_source(source)
        assert errors == []

    def test_forbidden_imports_rejected(self) -> None:
        source = """
import subprocess
from plugins.base_plugin import BasePlugin, PluginResult

class Malo(BasePlugin):
    name = "malo"
    description = "x"
    triggers = ("x",)
    def execute(self, query: str) -> PluginResult:
        return PluginResult("x", True, "x")
"""
        errors = validate_plugin_source(source)
        assert any("forbidden import" in e for e in errors)

    def test_forbidden_calls_rejected(self) -> None:
        source = """
from plugins.base_plugin import BasePlugin, PluginResult

class Malo(BasePlugin):
    name = "malo"
    description = "x"
    triggers = ("x",)
    def execute(self, query: str) -> PluginResult:
        eval("1+1")
        return PluginResult("x", True, "x")
"""
        errors = validate_plugin_source(source)
        assert any("forbidden call" in e for e in errors)

    def test_missing_base_class_rejected(self) -> None:
        source = """
class SoloClase:
    pass
"""
        errors = validate_plugin_source(source)
        assert any("must define a class that inherits from BasePlugin" in e for e in errors)

    def test_write_candidate_validates(self) -> None:
        with TemporaryDirectory() as tmp:
            target_dir = Path(tmp)
            source = (
                "from plugins.base_plugin import BasePlugin, PluginResult\n"
                "\n"
                "class TestPlugin(BasePlugin):\n"
                '    name = "test"\n'
                '    description = "test"\n'
                '    triggers = ("test",)\n'
                "    def execute(self, query: str) -> PluginResult:\n"
                '        return PluginResult("test", True, "ok")\n'
            )
            path = write_candidate(target_dir, "test", source)
            assert path.name == "test.py"
            assert path.exists()
            assert path.read_text(encoding="utf-8") == source

    def test_write_candidate_rejects_invalid(self) -> None:
        with TemporaryDirectory() as tmp:
            target_dir = Path(tmp)
            source = "invalid python"
            with pytest.raises(ValueError, match="invalid plugin"):
                write_candidate(target_dir, "bad", source)

    def test_write_candidate_rejects_bad_name(self) -> None:
        with TemporaryDirectory() as tmp:
            target_dir = Path(tmp)
            source = """
from plugins.base_plugin import BasePlugin, PluginResult

class TestPlugin(BasePlugin):
    name = "test"
    description = "test"
    triggers = ("test",)
    def execute(self, query: str) -> PluginResult:
        return PluginResult("test", True, "ok")
"""
            with pytest.raises(ValueError, match="name must match"):
                write_candidate(target_dir, "123bad", source)


class TestVoiceEngine:
    """Speech preparation and language mapping."""

    def test_prepare_speech_strips_markdown(self) -> None:
        raw = "**Hola** `código` [enlace](https://example.com) ```bloque```"
        cleaned = prepare_speech(raw)
        assert "Hola" in cleaned
        assert "código" in cleaned
        assert "enlace" in cleaned
        assert "bloque" not in cleaned  # fenced code removed
        assert "https://example.com" not in cleaned

    def test_prepare_speech_truncates(self) -> None:
        raw = " ".join(["palabra"] * 500)
        cleaned = prepare_speech(raw, limit=100)
        assert len(cleaned) <= 110  # limit + ellipsis
        assert cleaned.endswith("…")

    def test_voice_for_language(self) -> None:
        assert voice_for_language("es-ES") == "es-ES-AlvaroNeural"
        assert voice_for_language("es-MX") == "es-MX-JorgeNeural"
        assert voice_for_language("en-US") == "en-US-GuyNeural"
        assert voice_for_language("pt-BR") == "pt-BR-AntonioNeural"
        assert voice_for_language("fr-FR") == "fr-FR-HenriNeural"
        assert voice_for_language("de-DE") == "es-ES-AlvaroNeural"  # fallback

    def test_voice_for_language_alias(self) -> None:
        assert voice_for_language("es") == "es-ES-AlvaroNeural"
        assert voice_for_language("en") == "en-US-GuyNeural"