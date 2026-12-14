from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, Field, PositiveFloat, PositiveInt, field_validator

BUSINESS_RULES = Path(__file__).resolve().parents[2] / "config" / "business_rules.yaml"


class BillerTiming(BaseModel):
    live_timeout_seconds: PositiveFloat
    async_timeout_minutes: PositiveFloat
    unknown_retry_minutes: Annotated[tuple[PositiveInt, ...], Field(min_length=1)]

    @field_validator("unknown_retry_minutes")
    @classmethod
    def ascending_delays(cls, delays: tuple[int, ...]) -> tuple[int, ...]:
        if tuple(sorted(set(delays))) != delays:
            raise ValueError("Retry offsets must be strictly increasing")
        return delays


class PaymentRules(BaseModel):
    billers: BillerTiming
    inquiry_validity_minutes: PositiveInt
    payment_worker_poll_seconds: PositiveFloat = 1
    payment_worker_batch_size: PositiveInt = 20
    payment_notification_retry_seconds: PositiveFloat = 30
    timezone: str = "Africa/Cairo"
    currency: str = "EGP"

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as error:
            raise ValueError(f"unknown timezone {value!r}") from error
        return value

    @classmethod
    def load(cls, path: Path = BUSINESS_RULES) -> "PaymentRules":
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
