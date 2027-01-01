"""Unit tests for environment-backed application settings."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from core.config import PROJECT_ROOT, Settings, get_settings

ENVIRONMENT_FIELDS = tuple(field.upper() for field in Settings.model_fields)


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    for field in ENVIRONMENT_FIELDS:
        monkeypatch.delenv(field, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_defaults_without_env_file() -> None:
    settings = Settings(_env_file=None)

    assert settings.llm_provider == "nvidia_nim"
    assert settings.llm_base_url == "https://integrate.api.nvidia.com/v1"
    assert settings.llm_model == "meta/llama-3.3-70b-instruct"
    assert settings.llm_timeout_seconds == 30.0
    assert settings.llm_max_tokens == 512
    assert settings.llm_temperature == 0.3
    assert settings.log_level == "INFO"
    assert settings.voice_enabled is False
    assert settings.voice_language == "es-ES"
    assert settings.voice_rate == 175
    assert settings.assistant_name == "Asistente"
    assert settings.plugins_dir == Path("plugins")
    assert settings.workflows_path == PROJECT_ROOT / "workflows"
    assert settings.llm_configured is False


def test_values_are_loaded_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o-mini")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("VOICE_ENABLED", "true")
    monkeypatch.setenv("VOICE_RATE", "220")
    monkeypatch.setenv("ASSISTANT_NAME", "Jarvis")

    settings = Settings(_env_file=None)

    assert settings.llm_provider == "openai"
    assert settings.llm_model == "gpt-4o-mini"
    assert settings.log_level == "DEBUG"
    assert settings.voice_enabled is True
    assert settings.voice_rate == 220
    assert settings.assistant_name == "Jarvis"


def test_api_key_is_stored_as_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "super-secret-value")

    settings = Settings(_env_file=None)

    assert isinstance(settings.llm_api_key, SecretStr)
    assert settings.api_key == "super-secret-value"
    assert settings.llm_configured is True
    assert "super-secret-value" not in str(settings.llm_api_key)
    assert "super-secret-value" not in repr(settings.llm_api_key)


def test_base_url_trailing_slash_is_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1/")

    settings = Settings(_env_file=None)

    assert settings.llm_base_url == "https://api.example.com/v1"


def test_relative_directories_resolve_against_project_root() -> None:
    settings = Settings(
        _env_file=None,
        plugins_dir=Path("custom_plugins"),
        log_dir=Path("custom_logs"),
    )

    assert settings.plugins_path == PROJECT_ROOT / "custom_plugins"
    assert settings.log_path == PROJECT_ROOT / "custom_logs"


def test_absolute_directories_are_preserved() -> None:
    absolute_plugins = PROJECT_ROOT / "absolute_plugins"
    absolute_logs = PROJECT_ROOT / "absolute_logs"

    settings = Settings(_env_file=None, plugins_dir=absolute_plugins, log_dir=absolute_logs)

    assert settings.plugins_path == absolute_plugins
    assert settings.log_path == absolute_logs


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("LLM_BASE_URL", "ftp://api.example.com"),
        ("LLM_BASE_URL", "not-a-url"),
        ("LLM_TEMPERATURE", "2.5"),
        ("LLM_TEMPERATURE", "-0.1"),
        ("LLM_MAX_TOKENS", "0"),
        ("LLM_TIMEOUT_SECONDS", "0"),
        ("VOICE_RATE", "50"),
        ("VOICE_LISTEN_TIMEOUT", "-1"),
        ("LOG_LEVEL", "TRACE"),
        ("ASSISTANT_NAME", "   "),
    ],
)
def test_invalid_values_are_rejected(monkeypatch: pytest.MonkeyPatch, variable: str, value: str) -> None:
    monkeypatch.setenv(variable, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_get_settings_is_cached() -> None:
    assert get_settings() is get_settings()
