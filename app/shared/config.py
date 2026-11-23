"""Application settings. Values come from environment variables."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "PayLink"
    app_version: str = "0.1.0"
    database_url: str = "postgresql+psycopg://paylink:paylink_dev_only@localhost:5432/paylink"


@lru_cache
def get_settings() -> Settings:
    return Settings()
