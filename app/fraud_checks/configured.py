"""Runtime-configured fraud service (FR-24 / US-29).

Reads limits and velocity rules through a 60-second cache and exposes audited
admin update methods. The pure ``FraudService`` remains available for tests and
default composition without a database configuration document.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.payment_processing.contracts import Principal

from .cache import FraudConfigCache
from .config import FraudRules, SinglePaymentLimits, VelocityRule
from .repository import FraudConfigRepository
from .service import FraudService, utc_now

PENDING_CONFIG_WRITE = "fraud_checks.pending_config_write"
LIMIT_AUDIT_ACTION = "ADMIN_LIMIT_CHANGED"


def _money(value: Decimal | str, label: str) -> Decimal:
    if isinstance(value, Decimal):
        return value
    if isinstance(value, str):
        return Decimal(value)
    raise TypeError(f"{label} must be a Decimal or decimal string")


class ConfiguredFraudService:
    """``FraudPort`` adapter backed by the cached runtime configuration."""

    def __init__(
        self,
        repository: FraudConfigRepository,
        cache: FraudConfigCache,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._repository = repository
        self._cache = cache
        self._clock = clock

    def current(self, session: Session) -> FraudRules:
        """Return the active rules using the same cache path as payment checking."""
        if session.info.get(PENDING_CONFIG_WRITE):
            return self._repository.load(session)
        return self._cache.get(session)

    def rejection_reason(
        self,
        session: Session,
        payer: Principal,
        reference: UUID,
        amount: Decimal,
    ) -> str | None:
        rules = self.current(session)
        return FraudService(rules, self._clock).rejection_reason(session, payer, reference, amount)

    def update_daily_limit(
        self,
        session: Session,
        level: str,
        amount: Decimal | str,
        *,
        actor: UUID | None,
        reason: str,
    ) -> FraudRules:
        value = _money(amount, "daily limit")
        return self._update(
            session,
            lambda current: current.model_copy(
                update={
                    "limits": current.limits.model_copy(
                        update={
                            "daily_payment_limit": {
                                **current.limits.daily_payment_limit,
                                level: value,
                            }
                        }
                    )
                }
            ),
            actor=actor,
            reason=reason,
        )

    def update_single_payment_limits(
        self,
        session: Session,
        minimum: Decimal | str,
        maximum: Decimal | str,
        *,
        actor: UUID | None,
        reason: str,
    ) -> FraudRules:
        low = _money(minimum, "single-payment minimum")
        high = _money(maximum, "single-payment maximum")
        return self._update(
            session,
            lambda current: current.model_copy(
                update={
                    "limits": current.limits.model_copy(
                        update={"single_payment": SinglePaymentLimits(min=low, max=high)}
                    )
                }
            ),
            actor=actor,
            reason=reason,
        )

    def update_velocity(
        self,
        session: Session,
        *,
        max_payments: int,
        window_seconds: int,
        block_minutes: int,
        actor: UUID | None,
        reason: str,
    ) -> FraudRules:
        return self._update(
            session,
            lambda current: current.model_copy(
                update={
                    "fraud": current.fraud.model_copy(
                        update={
                            "velocity": VelocityRule(
                                max_payments=max_payments,
                                window_seconds=window_seconds,
                                block_minutes=block_minutes,
                            )
                        }
                    )
                }
            ),
            actor=actor,
            reason=reason,
        )

    def replace_all(
        self,
        session: Session,
        rules: FraudRules,
        *,
        actor: UUID | None,
        reason: str,
    ) -> FraudRules:
        return self._update(session, lambda _current: rules, actor=actor, reason=reason)

    def _update(
        self,
        session: Session,
        mutate: Callable[[FraudRules], FraudRules],
        *,
        actor: UUID | None,
        reason: str,
    ) -> FraudRules:
        def validated(current: FraudRules) -> FraudRules:
            updated = mutate(current)
            return FraudRules.model_validate(updated.model_dump(mode="json"))

        saved = self._repository.update(
            session,
            validated,
            actor=actor,
            reason=reason,
            action=LIMIT_AUDIT_ACTION,
        )
        self._mark_pending_write(session)
        return saved

    def _mark_pending_write(self, session: Session) -> None:
        if session.info.get(PENDING_CONFIG_WRITE):
            return
        session.info[PENDING_CONFIG_WRITE] = True

        def _after_transaction_end(active_session: Session, _transaction) -> None:
            active_session.info.pop(PENDING_CONFIG_WRITE, None)
            self._cache.invalidate()

        event.listen(session, "after_transaction_end", _after_transaction_end, once=True)
