"""Tests for friendly app resolution and short human replies."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest

from core import apps
from core.apps import (
    existing_path,
    find_alias,
    normalize_app_name,
    open_application,
    resolve_application,
    strip_launch_verb,
)
from core.replies import (
    clean_text,
    describe_action,
    describe_action_failure,
    finalize_reply,
    is_pure_action_json,
    looks_like_action_json,
    shorten_reply,
)
from plugins.app_launcher import AppLauncherPlugin


class TestAppNames:
    def test_normalize_and_strip_verb(self) -> None:
        assert normalize_app_name("Google_Chrome") == "google chrome"
        assert strip_launch_verb("abre el Chrome") == "Chrome"
        assert strip_launch_verb("abreme la calculadora") == "calculadora"

    def test_aliases_cover_spanish_and_english(self) -> None:
        assert find_alias("abre chrome") == "chrome"
        assert find_alias("abrir calculadora") == "calculator"
        assert find_alias("navegador") == "browser"
        assert find_alias("bloc de notas") == "notepad"

    def test_resolve_application_uses_catalog(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(apps, "_resolve_windows", lambda spec, key: r"C:\fake\chrome.exe")
        app = resolve_application("abre el chrome")
        assert app is not None
        assert app.key == "chrome"
        assert app.target == r"C:\fake\chrome.exe"

    def test_resolve_application_returns_none_for_unknown(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(apps, "_resolve_windows", lambda spec, key: None)
        monkeypatch.setattr(apps, "_resolve_freeform", lambda name: None)
        assert resolve_application("programa inexistente") is None

    def test_missing_browser_falls_back_to_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_resolve(spec: apps.AppSpec, key: str) -> str | None:
            return r"C:\fake\brave.exe" if key == "browser" else None

        monkeypatch.setattr(apps, "_resolve_windows", fake_resolve)
        app = resolve_application("chrome")
        assert app is not None
        assert app.key == "browser"
        assert app.target == r"C:\fake\brave.exe"

    def test_open_application_returns_short_message(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            apps,
            "resolve_application",
            lambda name: apps.ResolvedApp("notepad", "el bloc de notas", r"C:\notepad.exe"),
        )
        monkeypatch.setattr(apps, "launch_resolved", lambda app: None)
        assert open_application("notepad") == "Abrí el bloc de notas."

    def test_open_application_raises_for_unknown(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(apps, "resolve_application", lambda name: None)
        with pytest.raises(ValueError, match="could not find"):
            open_application("missing")

    def test_existing_path_understands_home_folders(self) -> None:
        assert existing_path("Descargas") == Path.home() / "Downloads"

    def test_existing_path_returns_none_for_missing(self) -> None:
        assert existing_path("no-existe-12345") is None


class TestReplies:
    def test_action_json_is_detected(self) -> None:
        assert looks_like_action_json('{"action": "open_app", "args": {}}')
        assert looks_like_action_json('```json\n{"tool": "system_status"}\n```')
        assert not looks_like_action_json("Hola, ¿en qué te ayudo?")

    def test_pure_action_json_requires_a_whole_object(self) -> None:
        assert is_pure_action_json('{"action": "open_app", "args": {}}')
        assert is_pure_action_json('```json\n{"tool": "system_status"}\n```')
        assert not is_pure_action_json('Ejemplo: {"action": "open_app", "args": {}}')

    def test_action_json_becomes_short_confirmation(self) -> None:
        assert finalize_reply('{"action": "open_app", "args": {"name": "Chrome"}}') == "Abrí Chrome."
        assert finalize_reply('{"tool": "get_system_info", "args": {}}') == "Revisé el estado del equipo."

    def test_finish_action_uses_answer(self) -> None:
        assert finalize_reply('{"action": "finish", "args": {"answer": "Listo, ya está."}}') == "Listo, ya está."

    def test_long_reply_is_shortened(self) -> None:
        text = "Primera frase. Segunda frase. Tercera frase que no debería salir."
        assert shorten_reply(text, max_sentences=2) == "Primera frase. Segunda frase."
        long_text = "palabra " * 100
        result = shorten_reply(long_text, max_chars=50)
        assert len(result) <= 51
        assert result.endswith("…")

    def test_clean_text_removes_markdown_and_urls(self) -> None:
        text = "Mira **esto** en [Google](https://google.com) o https://example.com `code`"
        assert clean_text(text) == "Mira esto en Google o code"

    def test_empty_reply_falls_back(self) -> None:
        assert finalize_reply("") == "Listo."

    def test_describe_action_failure_is_short(self) -> None:
        assert describe_action_failure("open_app", {"name": "Chrome"}) == "No encontré Chrome."
        assert describe_action_failure("open_path", {"path": "x"}) == "No encontré ese archivo."

    def test_describe_action_known_tools(self) -> None:
        assert describe_action("remember", {"text": "x"}) == "Lo recordaré."
        assert describe_action("screenshot", {}) == "Tomé una captura."


class TestLauncherMatching:
    def test_spanish_launch_verbs_are_routed(self) -> None:
        launcher = AppLauncherPlugin()
        assert launcher.match_score("abre chrome") == 200
        assert launcher.match_score("abrir calculadora") == 200
        assert launcher.match_score("abreme la calculadora") == 200

    def test_false_positives_are_ignored(self) -> None:
        launcher = AppLauncherPlugin()
        assert launcher.match_score("what is open source") == 0
        assert launcher.match_score("explain open standards") == 0

    def test_bare_verb_asks_for_a_target(self) -> None:
        launcher = AppLauncherPlugin()
        assert launcher.match_score("open") == 150
        assert launcher.execute("open").message == "¿Qué quieres que abra?"
        assert launcher.execute("pon").message == "¿Qué quieres que abra?"


class TestAssistantReplyFinalization:
    def test_raw_tool_json_is_executed_and_summarized(self) -> None:
        from main import Assistant

        assistant = object.__new__(Assistant)
        assistant._agent = Mock()
        assistant._agent.execute.return_value = "ok"

        reply = assistant._finalize_model_reply(
            '{"action": "open_app", "args": {"name": "Chrome"}}'
        )

        assert reply == "Abrí Chrome."
        assistant._agent.execute.assert_called_once_with("open_app", {"name": "Chrome"})

    def test_raw_tool_json_failure_is_short(self) -> None:
        from main import Assistant

        assistant = object.__new__(Assistant)
        assistant._agent = Mock()
        assistant._agent.execute.side_effect = KeyError("unknown tool")

        reply = assistant._finalize_model_reply('{"action": "missing_tool", "args": {}}')

        assert reply == "No pude completarlo."

    def test_embedded_json_example_is_not_executed(self) -> None:
        from main import Assistant

        assistant = object.__new__(Assistant)
        assistant._agent = Mock()

        reply = assistant._finalize_model_reply(
            'Ejemplo: {"action": "open_app", "args": {"name": "Chrome"}}'
        )

        assistant._agent.execute.assert_not_called()
        assert "{" not in reply
        assert "action" not in reply
