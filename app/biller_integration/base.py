import asyncio
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum


class BillerStatus(str, Enum):
    """Standard result status returned by a biller."""
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    PENDING = "PENDING"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class BillerRequest:
    """Common payment data sent to any biller."""
    payment_ref: str
    customer_identifier: str
    amount: Decimal
    callback_url: str | None = None


@dataclass(frozen=True)
class BillerResult:
    """Standardized result received from a biller."""
    payment_ref: str
    status: BillerStatus
    biller_ref: str | None = None
    error_code: str | None = None
    reason: str | None = None


def _unknown_result(payment_ref: str, reason: str) -> BillerResult:
    """Build an UNKNOWN result with a support-readable reason."""
    return BillerResult(
        payment_ref=payment_ref,
        status=BillerStatus.UNKNOWN,
        reason=reason,
    )


class BillerAdapter(ABC):
    """Base interface hiding biller-specific communication.

    Subclasses overriding __init__ must call super().__init__(timeout_s).
    """

    def __init__(self, timeout_s: float = 10.0):
        self.timeout_s = timeout_s

    async def pay(self, request: BillerRequest) -> BillerResult:
        """Execute payment; timeouts and adapter errors become UNKNOWN."""
        try:
            result = await asyncio.wait_for(
                self._pay(request), timeout=self.timeout_s
            )
        except asyncio.TimeoutError:
            logging.exception("Biller timeout: payment_ref=%s", request.payment_ref)
            return _unknown_result(request.payment_ref, "biller timeout")
        except Exception:
            logging.exception(
                "Unexpected adapter error: payment_ref=%s", request.payment_ref
            )
            return _unknown_result(
                request.payment_ref, "unexpected adapter error"
            )

        if not isinstance(result, BillerResult):
            logging.error("Invalid adapter result: payment_ref=%s", request.payment_ref)
            return _unknown_result(
                request.payment_ref, "invalid adapter result"
            )
        return result

    @abstractmethod
    async def _pay(self, request: BillerRequest) -> BillerResult:
        """Implement biller communication in a concrete adapter."""
        raise NotImplementedError
    