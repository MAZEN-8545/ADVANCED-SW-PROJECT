"""Application settings. Values come from environment variables."""

from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "PayLink"
    app_version: str = "0.1.0"
    database_url: str = "postgresql+psycopg://paylink:paylink_dev_only@localhost:5432/paylink"
    auth_token_secret: SecretStr | None = None
    auth_token_ttl_seconds: int = Field(default=300, gt=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()
