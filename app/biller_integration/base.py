from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.payment_processing.contracts import PayableService


@dataclass(frozen=True)
class BillerInquiry:
    """Validated inquiry details returned by an adapter.

    ``amount`` is always present. ``customer_name`` and ``currency`` are optional
    because not every biller (or customer-defined top-up service) returns them.
    """

    amount: Decimal
    customer_name: str | None = None
    currency: str | None = None


class BillerStatus(StrEnum):
    """Standard result status returned by a biller."""

    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    PENDING = "PENDING"
    UNKNOWN = "UNKNOWN"
    UNSUPPORTED = "UNSUPPORTED"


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

    async def inquire(self, service: PayableService) -> BillerInquiry | Decimal | BillerResult:
        """Inquire a bill amount; timeouts and adapter errors become UNKNOWN."""
        try:
            result = await asyncio.wait_for(self._inquire(service), timeout=self.timeout_s)
        except TimeoutError:
            logging.exception("Biller timeout: service_id=%s", service.service_id)
            return _unknown_result(service.service_id, "biller timeout")
        except Exception:
            logging.exception("Unexpected adapter error: service_id=%s", service.service_id)
            return _unknown_result(service.service_id, "unexpected adapter error")

        if isinstance(result, Decimal | BillerInquiry | BillerResult):
            return result
        logging.error("Invalid adapter inquiry result: service_id=%s", service.service_id)
        return _unknown_result(service.service_id, "invalid adapter result")

    async def _inquire(self, service: PayableService) -> BillerInquiry | Decimal | BillerResult:
        """Default inquiry: explicitly unsupported, never raising."""
        return BillerResult(
            payment_ref=service.service_id,
            status=BillerStatus.UNSUPPORTED,
            reason="inquiry is unsupported by this biller",
        )

    @abstractmethod
    async def _pay(self, request: BillerRequest) -> BillerResult:
        """Implement biller communication in a concrete adapter."""
        raise NotImplementedError
