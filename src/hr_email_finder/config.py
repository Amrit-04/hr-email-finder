"""Application configuration loaded from environment variables and persisted settings."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppConfig(BaseSettings):
    """Runtime configuration from environment / .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = Field(default="127.0.0.1", alias="HR_FINDER_HOST")
    port: int = Field(default=8787, alias="HR_FINDER_PORT")
    db_path: Path = Field(default=Path("data/hr_email_finder.db"), alias="HR_FINDER_DB_PATH")
    log_level: str = Field(default="INFO", alias="HR_FINDER_LOG_LEVEL")

    freellmapi_base_url: str = Field(default="http://127.0.0.1:3001", alias="FREELLMAPI_BASE_URL")
    freellmapi_api_key: str = Field(default="", alias="FREELLMAPI_API_KEY")
    freellmapi_model: str = Field(default="gemini-2.5-flash", alias="FREELLMAPI_MODEL")

    search_engine: str = Field(default="auto", alias="HR_FINDER_SEARCH_ENGINE")
    max_results_per_query: int = Field(default=8, alias="HR_FINDER_MAX_RESULTS")
    cache_enabled: bool = Field(default=True, alias="HR_FINDER_CACHE_ENABLED")
    cache_ttl_hours: int = Field(default=24, alias="HR_FINDER_CACHE_TTL_HOURS")
    default_location: str = Field(default="India", alias="HR_FINDER_DEFAULT_LOCATION")
    enable_llm_extraction: bool = Field(default=True, alias="HR_FINDER_ENABLE_LLM_EXTRACTION")
    enable_grounding_fallback: bool = Field(
        default=False, alias="HR_FINDER_ENABLE_GROUNDING_FALLBACK"
    )
    rate_limit_rps: float = Field(default=2.0, alias="HR_FINDER_RATE_LIMIT_RPS")
    request_timeout_sec: float = Field(default=20.0, alias="HR_FINDER_REQUEST_TIMEOUT_SEC")


@lru_cache(maxsize=1)
def get_config() -> AppConfig:
    """Return cached configuration instance."""
    return AppConfig()


def reset_config_cache() -> None:
    """Clear cached configuration (useful in tests)."""
    get_config.cache_clear()


def mask_secret(secret: str | None) -> str:
    """Return a masked display string for an API key without exposing it."""
    if not secret:
        return ""
    stripped = secret.strip()
    if len(stripped) <= 8:
        return "•" * len(stripped)
    return f"{stripped[:4]}••••{stripped[-4:]}"


def resolve_db_path(config: AppConfig) -> Path:
    """Resolve DB path and ensure parent directory exists."""
    env_override = os.getenv("HR_FINDER_DB_PATH")
    path = Path(env_override) if env_override else config.db_path
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    return path
