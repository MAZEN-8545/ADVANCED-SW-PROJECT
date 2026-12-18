"""Fraud Checks module.

Owner: Mothtar | Pattern: Chain of Responsibility
Keep the public interface small: other modules import only from here.
"""

from .cache import FraudConfigCache
from .config import FraudRules, LimitsConfig, SinglePaymentLimits, VelocityRule
from .configured import ConfiguredFraudService
from .models import FraudAttempt, FraudConfig
from .repository import FraudConfigRepository
from .service import (
    REASON_ACCOUNT_BLOCKED,
    REASON_DAILY_LIMIT,
    REASON_SINGLE_PAYMENT_LIMITS,
    REASON_VELOCITY_LIMIT,
    BlockedAccountCheck,
    DailyLimitCheck,
    FraudAdapter,
    FraudDecision,
    FraudService,
    SinglePaymentLimitCheck,
    VelocityCheck,
    rejection_reason,
)

__all__ = [
    "BlockedAccountCheck",
    "ConfiguredFraudService",
    "DailyLimitCheck",
    "FraudAdapter",
    "FraudAttempt",
    "FraudConfig",
    "FraudConfigCache",
    "FraudConfigRepository",
    "FraudDecision",
    "FraudRules",
    "FraudService",
    "LimitsConfig",
    "REASON_ACCOUNT_BLOCKED",
    "REASON_DAILY_LIMIT",
    "REASON_SINGLE_PAYMENT_LIMITS",
    "REASON_VELOCITY_LIMIT",
    "SinglePaymentLimitCheck",
    "SinglePaymentLimits",
    "VelocityCheck",
    "VelocityRule",
    "rejection_reason",
]
