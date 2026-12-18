"""Admin HTTP boundary for runtime fee, promotion and commission configuration (FR-24).

Every write requires an ``admin`` bearer token, carries a required audit reason, commits
only after the configuration and its audit row succeed, and returns the resulting rules.
Monetary request values must be decimal strings; JSON numbers are rejected so money
never passes through binary floating point.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints
from sqlalchemy.orm import Session

from app.shared.auth import Admin
from app.shared.db import get_session

from .config import (
    CommissionRule,
    FeesRules,
    FixedRule,
    PercentageRule,
    PromotionRule,
    TierConfig,
    TieredRule,
)
from .service import ConfiguredFeeService

router = APIRouter(prefix="/api/admin/fees", tags=["admin-config"])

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
FeeKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FixedRuleBody(_Request):
    type: Literal["fixed"]
    amount: Money


class PercentageRuleBody(_Request):
    type: Literal["percentage"]
    rate: Money
    minimum: Money = Field(default=Decimal("0.00"))
    rounding: Literal["ROUND_HALF_UP"] = "ROUND_HALF_UP"


class TierBody(_Request):
    up_to: Money | None = None
    above: Money | None = None
    fee: Money


class TieredRuleBody(_Request):
    type: Literal["tiered"]
    tiers: tuple[TierBody, ...]


FeeRuleBody = Annotated[
    FixedRuleBody | PercentageRuleBody | TieredRuleBody,
    Field(discriminator="type"),
]


class PromotionBody(_Request):
    biller: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
        | None
    ) = None
    start_date: date | None = None
    end_date: date | None = None


class CommissionBody(_Request):
    agent_share_of_fee: Money


class FeeConfigReplaceRequest(_Request):
    reason: Reason
    fees: dict[FeeKey, FeeRuleBody]
    promotion: PromotionBody = Field(default_factory=PromotionBody)
    commission: CommissionBody


class FeeRuleUpdateRequest(_Request):
    reason: Reason
    rule: FeeRuleBody


class PromotionUpdateRequest(_Request):
    reason: Reason
    promotion: PromotionBody | None


class CommissionUpdateRequest(_Request):
    reason: Reason
    agent_share_of_fee: Money


def get_fee_config_service(request: Request) -> ConfiguredFeeService:
    service = getattr(request.app.state, "fee_config_service", None)
    if service is None or not hasattr(service, "update_fee_rule"):
        raise HTTPException(503, "fee configuration service is not configured")
    return service


FeeConfig = Annotated[ConfiguredFeeService, Depends(get_fee_config_service)]


def _to_rule(body: FixedRuleBody | PercentageRuleBody | TieredRuleBody):
    if isinstance(body, FixedRuleBody):
        return FixedRule(type="fixed", amount=body.amount)
    if isinstance(body, PercentageRuleBody):
        return PercentageRule(
            type="percentage",
            rate=body.rate,
            minimum=body.minimum,
            rounding=body.rounding,
        )
    return TieredRule(
        type="tiered",
        tiers=tuple(
            TierConfig(up_to=tier.up_to, above=tier.above, fee=tier.fee) for tier in body.tiers
        ),
    )


def _to_promotion(body: PromotionBody | None) -> PromotionRule | None:
    if body is None:
        return None
    return PromotionRule(
        biller=body.biller,
        start_date=body.start_date,
        end_date=body.end_date,
    )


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
    return rules


@router.get("", response_model=FeesRules, responses=AUTH_RESPONSES)
def get_fee_config(_admin: Admin, service: FeeConfig, session: SessionDep):
    """Read the active fee, promotion and commission document."""
    return service.current(session)


@router.put("", response_model=FeesRules, responses=AUTH_RESPONSES)
def replace_fee_config(
    body: FeeConfigReplaceRequest,
    admin: Admin,
    service: FeeConfig,
    session: SessionDep,
):
    """Replace the whole fee document (bulk administration or recovery)."""

    def operation():
        rules = FeesRules(
            fees={key: _to_rule(rule) for key, rule in body.fees.items()},
            promotion=_to_promotion(body.promotion) or PromotionRule(),
            commission=CommissionRule(agent_share_of_fee=body.commission.agent_share_of_fee),
        )
        return service.replace_all(
            session,
            rules,
            actor=admin.account_id,
            reason=body.reason,
        )

    return _commit_or_validation_error(session, operation)


@router.put("/rules/{key}", response_model=FeesRules, responses=AUTH_RESPONSES)
def update_fee_rule(
    key: FeeKey,
    body: FeeRuleUpdateRequest,
    admin: Admin,
    service: FeeConfig,
    session: SessionDep,
):
    """Add or replace one rule keyed by service public id or biller code."""

    def operation():
        return service.update_fee_rule(
            session,
            key,
            _to_rule(body.rule),
            actor=admin.account_id,
            reason=body.reason,
        )

    return _commit_or_validation_error(session, operation)


@router.put("/promotion", response_model=FeesRules, responses=AUTH_RESPONSES)
def update_promotion(
    body: PromotionUpdateRequest,
    admin: Admin,
    service: FeeConfig,
    session: SessionDep,
):
    """Set the single-biller promotion window, or clear it with ``null``."""

    def operation():
        return service.update_promotion(
            session,
            _to_promotion(body.promotion),
            actor=admin.account_id,
            reason=body.reason,
        )

    return _commit_or_validation_error(session, operation)


@router.put("/commission", response_model=FeesRules, responses=AUTH_RESPONSES)
def update_commission(
    body: CommissionUpdateRequest,
    admin: Admin,
    service: FeeConfig,
    session: SessionDep,
):
    """Change the agent share of the charged fee."""

    def operation():
        return service.update_commission(
            session,
            body.agent_share_of_fee,
            actor=admin.account_id,
            reason=body.reason,
        )

    return _commit_or_validation_error(session, operation)
