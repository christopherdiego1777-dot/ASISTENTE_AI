"""Typed configuration loaded from environment variables and the .env file."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[1]
VALID_LOG_LEVELS = frozenset({"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"})


class Settings(BaseSettings):
    """Runtime configuration for the assistant and its subsystems.

    Values come from environment variables first and from the project-level
    .env file as a fallback. Field names are matched case-insensitively.
    """

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    llm_provider: str = "nvidia_nim"
    llm_base_url: str = "https://integrate.api.nvidia.com/v1"
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = "meta/llama-3.3-70b-instruct"
    llm_timeout_seconds: float = Field(default=30.0, gt=0)
    llm_max_tokens: int = Field(default=512, gt=0, le=32768)
    llm_temperature: float = Field(default=0.3, ge=0.0, le=2.0)

    log_level: str = "INFO"
    log_dir: Path = Path("logs")

    voice_enabled: bool = False
    voice_language: str = "es-ES"
    voice_rate: int = Field(default=175, ge=80, le=400)
    voice_listen_timeout: float = Field(default=6.0, gt=0)
    voice_phrase_time_limit: float = Field(default=12.0, gt=0)

    assistant_name: str = "Asistente"
    plugins_dir: Path = Path("plugins")

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in VALID_LOG_LEVELS:
            raise ValueError(f"log_level must be one of {sorted(VALID_LOG_LEVELS)}")
        return normalized

    @field_validator("assistant_name", "llm_model", "voice_language")
    @classmethod
    def _reject_blank_values(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("value cannot be empty")
        return cleaned

    @field_validator("llm_base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        cleaned = value.strip().rstrip("/")
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("llm_base_url must be a valid HTTP or HTTPS URL")
        return cleaned

    @property
    def api_key(self) -> str:
        """Return the LLM API key as plain text, to be used only in headers."""
        return self.llm_api_key.get_secret_value().strip()

    @property
    def llm_configured(self) -> bool:
        """Whether the minimum credentials for remote LLM calls are present."""
        return bool(self.api_key and self.llm_model)

    @property
    def plugins_path(self) -> Path:
        """Absolute path to the directory that contains discoverable plugins."""
        return self.plugins_dir if self.plugins_dir.is_absolute() else PROJECT_ROOT / self.plugins_dir

    @property
    def log_path(self) -> Path:
        """Absolute path to the directory used for rotating log files."""
        return self.log_dir if self.log_dir.is_absolute() else PROJECT_ROOT / self.log_dir


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance shared across the process."""
    return Settings()
