import asyncio
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class BillerStatus(StrEnum):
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


@dataclass(frozen=True)
class BillerInquiry:
    """Result of a read-only bill inquiry.

    ``SUCCESS`` carries the bill amount, ``FAILED`` is a definitive refusal the
    customer can act on, and ``UNKNOWN`` means the biller could not answer.
    """

    status: BillerStatus
    amount: Decimal | None = None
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

    Subclasses overriding __init__ must call ``super().__init__(timeout_s, callback_url)``.
    """

    def __init__(self, timeout_s: float = 10.0, callback_url: str | None = None):
        self.timeout_s = timeout_s
        self.callback_url = callback_url

    async def pay(self, request: BillerRequest) -> BillerResult:
        """Execute payment; timeouts and adapter errors become UNKNOWN."""
        try:
            result = await asyncio.wait_for(self._pay(request), timeout=self.timeout_s)
        except TimeoutError:
            logging.exception("Biller timeout: payment_ref=%s", request.payment_ref)
            return _unknown_result(request.payment_ref, "biller timeout")
        except Exception:
            logging.exception("Unexpected adapter error: payment_ref=%s", request.payment_ref)
            return _unknown_result(request.payment_ref, "unexpected adapter error")

        if not isinstance(result, BillerResult):
            logging.error("Invalid adapter result: payment_ref=%s", request.payment_ref)
            return _unknown_result(request.payment_ref, "invalid adapter result")
        return result

    async def inquire(self, customer_identifier: str) -> BillerInquiry:
        """Return the current bill amount for a customer identifier.

        The default is UNKNOWN: a biller without an inquiry contract must never
        invent an amount. Adapters that support inquiry override this method.
        """
        return BillerInquiry(
            status=BillerStatus.UNKNOWN,
            error_code="NOT_SUPPORTED",
            reason="biller does not expose bill inquiry",
        )

    async def status(self, payment_ref: str) -> BillerResult:
        """Read-only payment status by PayLink reference; UNKNOWN is the safe default.

        ``UNKNOWN`` never authorizes releasing a hold, so a biller without a status
        contract keeps money held until its callback or settlement resolves it (A18).
        """
        return BillerResult(
            payment_ref=payment_ref,
            status=BillerStatus.UNKNOWN,
            error_code="NOT_SUPPORTED",
            reason="biller does not expose payment status",
        )

    @abstractmethod
    async def _pay(self, request: BillerRequest) -> BillerResult:
        """Implement biller communication in a concrete adapter."""
        raise NotImplementedError
