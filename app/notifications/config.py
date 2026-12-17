"""Notifications-owned loading and validation of retry configuration."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, PositiveInt, field_validator, model_validator

BUSINESS_RULES = Path(__file__).resolve().parents[2] / "config" / "business_rules.yaml"


class NotificationRules(BaseModel):
    """Retry limits, delays and worker settings from the ``notifications`` section."""

    max_retries: int = Field(ge=0)
    retry_delays_minutes: tuple[PositiveInt, ...]
    worker_poll_seconds: int = Field(default=1, gt=0, strict=True)
    worker_batch_size: int = Field(default=20, gt=0, strict=True)

    @field_validator("retry_delays_minutes")
    @classmethod
    def strictly_increasing_delays(cls, delays: tuple[int, ...]) -> tuple[int, ...]:
        if tuple(sorted(set(delays))) != delays:
            raise ValueError("retry delays must be strictly increasing")
        return delays

    @model_validator(mode="after")
    def delays_match_retries(self) -> NotificationRules:
        if len(self.retry_delays_minutes) != self.max_retries:
            raise ValueError("retry_delays_minutes must contain one delay per retry")
        return self

    @property
    def retry_delays(self) -> tuple[timedelta, ...]:
        return tuple(timedelta(minutes=minutes) for minutes in self.retry_delays_minutes)

    @classmethod
    def load(cls, path: Path = BUSINESS_RULES) -> NotificationRules:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("notifications"), dict):
            raise ValueError("business rules must define a notifications mapping")
        return cls.model_validate(data["notifications"])
