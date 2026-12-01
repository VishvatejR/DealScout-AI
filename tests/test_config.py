import pytest

from config import Settings


def test_production_mode_requires_postgresql():
    with pytest.raises(ValueError, match="requires a PostgreSQL"):
        Settings(app_env="production", database_url="sqlite:///data/dealscout.db")


def test_production_mode_accepts_postgresql():
    settings = Settings(app_env="production", database_url="postgresql://user:password@example.test/database")
    assert settings.is_remote_database is True


def test_development_mode_keeps_local_sqlite_support():
    settings = Settings(app_env="development", database_url="sqlite:///data/dealscout.db")
    assert settings.is_remote_database is False
