"""Environment and Streamlit-secret based application configuration."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _secret(name: str, default: Any = None) -> Any:
    """Read an environment variable first, then a Streamlit secret if available."""
    if name in os.environ:
        return os.environ[name]
    try:
        import streamlit as st

        return st.secrets.get(name, default)
    except Exception:
        return default


def _bool(name: str, default: bool = False) -> bool:
    return str(_secret(name, str(default))).strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(_secret(name, default))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Settings:
    app_env: str = field(default_factory=lambda: str(_secret("APP_ENV", "development")))
    database_url: str = field(default_factory=lambda: str(_secret("DATABASE_URL", "sqlite:///data/dealscout.db")))
    database_schema: str = field(default_factory=lambda: str(_secret("DATABASE_SCHEMA", "dealscout")).strip())
    database_connect_timeout_seconds: int = field(default_factory=lambda: _int("DB_CONNECT_TIMEOUT_SECONDS", 10))
    database_pool_size: int = field(default_factory=lambda: _int("DB_POOL_SIZE", 5))
    database_max_overflow: int = field(default_factory=lambda: _int("DB_MAX_OVERFLOW", 2))
    database_pool_recycle_seconds: int = field(default_factory=lambda: _int("DB_POOL_RECYCLE_SECONDS", 300))
    database_auto_init: bool = field(default_factory=lambda: _bool("DATABASE_AUTO_INIT", True))
    llm_provider: str = field(default_factory=lambda: str(_secret("LLM_PROVIDER", "gemini")).strip().lower())
    gemini_api_key: str = field(default_factory=lambda: str(_secret("GEMINI_API_KEY", "")))
    gemini_model: str = field(default_factory=lambda: str(_secret("GEMINI_MODEL", "gemini-3.1-flash-lite")))
    groq_api_key: str = field(default_factory=lambda: str(_secret("GROQ_API_KEY", "")))
    groq_model: str = field(default_factory=lambda: str(_secret("GROQ_MODEL", "openai/gpt-oss-20b")))
    llm_timeout_seconds: int = field(default_factory=lambda: _int("LLM_TIMEOUT_SECONDS", 20))
    llm_max_requests_per_day: int = field(default_factory=lambda: _int("LLM_MAX_REQUESTS_PER_DAY", 100))
    monitoring_enabled: bool = field(default_factory=lambda: _bool("MONITORING_ENABLED", False))
    authorized_feed_names: frozenset[str] = field(
        default_factory=lambda: frozenset(
            name.strip() for name in str(_secret("AUTHORIZED_FEED_NAMES", "")).split(",") if name.strip()
        )
    )
    authorized_feed_max_bytes: int = field(default_factory=lambda: _int("AUTHORIZED_FEED_MAX_BYTES", 2_000_000))

    def __post_init__(self) -> None:
        if self.app_env.strip().lower() in {"production", "cloud"} and not self.is_remote_database:
            raise ValueError("Production/cloud mode requires a PostgreSQL DATABASE_URL")

    @property
    def is_remote_database(self) -> bool:
        return self.database_url.strip().startswith(("postgresql://", "postgresql+psycopg://"))

    @property
    def llm_model(self) -> str:
        return self.gemini_model if self.llm_provider == "gemini" else self.groq_model

    @property
    def llm_api_key(self) -> str:
        return self.gemini_api_key if self.llm_provider == "gemini" else self.groq_api_key


def get_settings() -> Settings:
    return Settings()
