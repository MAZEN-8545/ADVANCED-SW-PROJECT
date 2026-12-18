"""Fraud-check configuration loaded from ``config/business_rules.yaml``.

Money values are parsed directly into ``Decimal``; floats are never used.
The runtime singleton document (FR-24) stores the same validated model.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, PositiveInt, field_validator, model_validator

BUSINESS_RULES = Path(__file__).resolve().parents[2] / "config" / "business_rules.yaml"
ZERO = Decimal("0.00")


class SinglePaymentLimits(BaseModel):
    """Global minimum and maximum bill amount (fee excluded, A3)."""

    min: Decimal
    max: Decimal

    @model_validator(mode="after")
    def ordered_bounds(self) -> SinglePaymentLimits:
        if self.min < ZERO:
            raise ValueError("single-payment minimum cannot be negative")
        if self.max <= ZERO:
            raise ValueError("single-payment maximum must be positive")
        if self.min > self.max:
            raise ValueError("single-payment minimum cannot exceed maximum")
        return self


class LimitsConfig(BaseModel):
    """Single-payment bounds and daily totals per verification level."""

    daily_payment_limit: dict[str, Decimal]
    single_payment: SinglePaymentLimits

    @field_validator("daily_payment_limit")
    @classmethod
    def valid_daily_limits(cls, values: dict[str, Decimal]) -> dict[str, Decimal]:
        if not {"basic", "verified"}.issubset(values):
            raise ValueError("daily limits must define both basic and verified levels")
        for level, amount in values.items():
            if amount <= ZERO:
                raise ValueError(f"daily limit for {level!r} must be positive")
        if values["verified"] < values["basic"]:
            raise ValueError("verified daily limit cannot be lower than the basic limit")
        return values


class VelocityRule(BaseModel):
    """Sliding-window burst rule (US-24 / FR-19)."""

    max_payments: PositiveInt
    window_seconds: PositiveInt
    block_minutes: PositiveInt


class FraudSection(BaseModel):
    velocity: VelocityRule


class FraudRules(BaseModel):
    """The fraud-relevant sections of the business-rules document."""

    timezone: str = "Africa/Cairo"
    limits: LimitsConfig
    fraud: FraudSection

    @field_validator("timezone")
    @classmethod
    def known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as error:
            raise ValueError(f"unknown timezone {value!r}") from error
        return value

    @property
    def velocity(self) -> VelocityRule:
        return self.fraud.velocity

    @classmethod
    def load(cls, path: Path = BUSINESS_RULES) -> FraudRules:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.model_validate(data)


VelocityConfig = VelocityRule
LimitsRule = LimitsConfig
