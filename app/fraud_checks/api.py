"""Admin HTTP boundary for runtime limits and velocity configuration (FR-24).

Routes require an ``admin`` bearer token and a non-empty audit reason. Writes commit
only after the configuration and shared audit row succeed and take effect on the next
payment decision (local cache invalidation; other processes within the 60-second TTL).
Monetary request values must be decimal strings, never JSON numbers.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    PositiveInt,
    StringConstraints,
)
from sqlalchemy.orm import Session

from app.shared.auth import Admin
from app.shared.db import get_session

from .config import FraudRules, LimitsConfig, SinglePaymentLimits, VelocityRule
from .configured import ConfiguredFraudService

router = APIRouter(prefix="/api/admin/limits", tags=["admin-config"])

SessionDep = Annotated[Session, Depends(get_session)]
AUTH_RESPONSES = {
    401: {"description": "Authentication required"},
    403: {"description": "Administrator role required"},
}


def _decimal_text(value: object) -> Decimal:
    if not isinstance(value, str):
        raise ValueError("monetary values must be decimal strings")
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise ValueError("invalid decimal value") from error
    if not parsed.is_finite():
        raise ValueError("monetary values must be finite")
    return parsed


Money = Annotated[Decimal, BeforeValidator(_decimal_text)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
DailyLevel = Literal["basic", "verified"]
Timezone = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SinglePaymentBody(_Request):
    min: Money
    max: Money


class LimitsBody(_Request):
    daily_payment_limit: dict[DailyLevel, Money]
    single_payment: SinglePaymentBody


class VelocityBody(_Request):
    max_payments: PositiveInt
    window_seconds: PositiveInt
    block_minutes: PositiveInt


class LimitsReplaceRequest(_Request):
    reason: Reason
    timezone: Timezone
    limits: LimitsBody
    velocity: VelocityBody


class DailyLimitUpdateRequest(_Request):
    reason: Reason
    amount: Money


class SinglePaymentUpdateRequest(_Request):
    reason: Reason
    min: Money
    max: Money


class VelocityUpdateRequest(_Request):
    reason: Reason
    max_payments: PositiveInt
    window_seconds: PositiveInt
    block_minutes: PositiveInt


class LimitsResponse(BaseModel):
    timezone: str
    limits: LimitsConfig
    velocity: VelocityRule


def get_fraud_config_service(request: Request) -> ConfiguredFraudService:
    service = getattr(request.app.state, "fraud_config_service", None)
    if service is None or not hasattr(service, "update_daily_limit"):
        raise HTTPException(503, "limit configuration service is not configured")
    return service


FraudConfig = Annotated[ConfiguredFraudService, Depends(get_fraud_config_service)]


def _response(rules: FraudRules) -> LimitsResponse:
    return LimitsResponse(timezone=rules.timezone, limits=rules.limits, velocity=rules.velocity)


def _commit_or_validation_error(session: Session, operation):
    try:
        rules = operation()
    except (ValueError, TypeError) as error:
        session.rollback()
        raise HTTPException(422, str(error)) from error
    except Exception:
        session.rollback()
        raise
    session.commit()
    return _response(rules)


@router.get("", response_model=LimitsResponse, responses=AUTH_RESPONSES)
def get_limits(_admin: Admin, service: FraudConfig, session: SessionDep):
    """Read the active limits, timezone and velocity rule."""
    return _response(service.current(session))


@router.put("", response_model=LimitsResponse, responses=AUTH_RESPONSES)
def replace_limits(
    body: LimitsReplaceRequest,
    admin: Admin,
    service: FraudConfig,
    session: SessionDep,
):
    """Replace the whole limits/fraud document."""

    def operation():
        rules = FraudRules(
            timezone=body.timezone,
            limits=LimitsConfig(
                daily_payment_limit=dict(body.limits.daily_payment_limit),
                single_payment=SinglePaymentLimits(
                    min=body.limits.single_payment.min,
                    max=body.limits.single_payment.max,
                ),
            ),
            fraud={"velocity": VelocityRule(**body.velocity.model_dump())},
        )
        return service.replace_all(
            session,
            rules,
            actor=admin.account_id,
            reason=body.reason,
        )

    return _commit_or_validation_error(session, operation)


@router.put("/daily/{level}", response_model=LimitsResponse, responses=AUTH_RESPONSES)
def update_daily_limit(
    level: DailyLevel,
    body: DailyLimitUpdateRequest,
    admin: Admin,
    service: FraudConfig,
    session: SessionDep,
):
    """Change the daily total for the ``basic`` or ``verified`` level."""

    def operation():
        return service.update_daily_limit(
            session,
            level,
            body.amount,
            actor=admin.account_id,
            reason=body.reason,
        )

    return _commit_or_validation_error(session, operation)


@router.put("/single-payment", response_model=LimitsResponse, responses=AUTH_RESPONSES)
def update_single_payment_limits(
    body: SinglePaymentUpdateRequest,
    admin: Admin,
    service: FraudConfig,
    session: SessionDep,
):
    """Change the global minimum and maximum bill amount (fee excluded)."""

    def operation():
        return service.update_single_payment_limits(
            session,
            body.min,
            body.max,
            actor=admin.account_id,
            reason=body.reason,
        )

    return _commit_or_validation_error(session, operation)


@router.put("/velocity", response_model=LimitsResponse, responses=AUTH_RESPONSES)
def update_velocity(
    body: VelocityUpdateRequest,
    admin: Admin,
    service: FraudConfig,
    session: SessionDep,
):
    """Change the sliding-window velocity threshold and temporary block duration."""

    def operation():
        return service.update_velocity(
            session,
            max_payments=body.max_payments,
            window_seconds=body.window_seconds,
            block_minutes=body.block_minutes,
            actor=admin.account_id,
            reason=body.reason,
        )

    return _commit_or_validation_error(session, operation)
