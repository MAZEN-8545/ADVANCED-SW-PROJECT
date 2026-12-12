"""The eight lifecycle states from the PayLink payment diagram."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class PaymentStatus(StrEnum):
    INITIATED = "Initiated"
    FUNDS_HELD = "FundsHeld"
    SENT_TO_BILLER = "SentToBiller"
    COMPLETED = "Completed"
    FAILED = "Failed"
    UNKNOWN = "Unknown"
    REJECTED = "Rejected"
    REFUNDED = "Refunded"


class IllegalTransition(ValueError):
    """Raised before changing a payment when the lifecycle forbids a transition."""


@dataclass(frozen=True)
class LifecycleState:
    status: PaymentStatus
    successors: tuple[PaymentStatus, ...] = ()

    def allows(self, target: PaymentStatus) -> bool:
        return target in self.successors

    def transition_to(self, target: PaymentStatus) -> LifecycleState:
        if not self.allows(target):
            raise IllegalTransition(f"Cannot transition from {self.status} to {target}")
        return STATES[target]


S = PaymentStatus
STATES = {
    S.INITIATED: LifecycleState(S.INITIATED, (S.FUNDS_HELD, S.REJECTED)),
    S.FUNDS_HELD: LifecycleState(S.FUNDS_HELD, (S.SENT_TO_BILLER,)),
    S.SENT_TO_BILLER: LifecycleState(S.SENT_TO_BILLER, (S.COMPLETED, S.FAILED, S.UNKNOWN)),
    S.COMPLETED: LifecycleState(S.COMPLETED),
    S.FAILED: LifecycleState(S.FAILED, (S.REFUNDED,)),
    S.UNKNOWN: LifecycleState(S.UNKNOWN, (S.COMPLETED, S.FAILED)),
    S.REJECTED: LifecycleState(S.REJECTED),
    S.REFUNDED: LifecycleState(S.REFUNDED),
}


class PaymentState:
    """Context that delegates transition rules to the current state object."""

    def __init__(self, status: PaymentStatus = PaymentStatus.INITIATED):
        self._state = STATES[status]

    @property
    def status(self) -> PaymentStatus:
        return self._state.status

    def can_transition_to(self, target: PaymentStatus) -> bool:
        return self._state.allows(target)

    def transition_to(self, target: PaymentStatus) -> None:
        self._state = self._state.transition_to(target)
