"""Настройки. Пароли только из окружения, прикладная роль фиксирована."""

from __future__ import annotations

from functools import lru_cache
from urllib.parse import urlsplit

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    migration_database_url: str
    test_database_url: str | None = None
    test_migration_database_url: str | None = None
    migtest_database_url: str | None = None
    app_db_user: str = "coldcall_app"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def app_username(self) -> str:
        return urlsplit(self.database_url).username or ""


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    username = settings.app_username
    if username != "coldcall_app":
        raise RuntimeError(
            "Приложение подключается только ролью coldcall_app с минимальными правами. "
            f"В DATABASE_URL указано: {username or 'пусто'}."
        )
    return settings
