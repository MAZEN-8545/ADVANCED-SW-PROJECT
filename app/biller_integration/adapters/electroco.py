from __future__ import annotations

import json
import logging
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

import httpx

from app.biller_integration.base import (
    BillerAdapter,
    BillerInquiry,
    BillerRequest,
    BillerResult,
    BillerStatus,
)

if TYPE_CHECKING:
    from app.payment_processing.contracts import PayableService

logger = logging.getLogger(__name__)

INQUIRY_STATUS_FIELD = "status"
INQUIRY_BILL_AMOUNT_FIELD = "bill_amount"
INQUIRY_FOUND_STATUS = "FOUND"

REASONS = {
    "METER_NOT_FOUND": "The electricity meter number does not exist or is not registered.",
    "ALREADY_PAID": "This bill has already been paid.",
    "AMOUNT_MISMATCH": "The payment amount does not match the bill amount.",
    "SERVICE_UNAVAILABLE": (
        "The electricity service is currently unavailable. Please try again later."
    ),
}


class ElectroCoAdapter(BillerAdapter):
    """Adapter for ElectroCo REST API v1 and v2."""

    def __init__(
        self,
        base_url: str,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
        api_version: str = "v1",
        signature: str | None = None,
        callback_url: str | None = None,
    ) -> None:
        super().__init__(timeout_s, callback_url)

        if api_version not in {"v1", "v2"}:
            raise ValueError(f"Unsupported ElectroCo API version: {api_version}")

        self.base_url = base_url.rstrip("/")
        self.transport = transport
        self.api_version = api_version
        self.signature = signature

    def _signature(self, body: bytes) -> str:
        """Return the configured signature placeholder.

        The body is provided so a future signing algorithm can use
        the exact bytes sent to ElectroCo.
        """
        return self.signature or ""

    @staticmethod
    def _to_piasters(amount: Decimal) -> int:
        """Convert EGP to piasters without rounding."""
        piasters = amount * Decimal("100")

        if piasters != piasters.to_integral_value():
            raise ValueError("Amount has sub-piaster precision.")

        return int(piasters)

    async def _inquire(self, service: PayableService) -> BillerInquiry | BillerResult:
        """Inquire the ElectroCo bill amount with a JSON GET."""
        async with httpx.AsyncClient(
            timeout=None,
            transport=self.transport,
        ) as client:
            response = await client.get(
                f"{self.base_url}/v1/inquiries/{service.customer_identifier}",
            )

        return self._translate_inquiry(service.service_id, response)

    async def _pay(self, request: BillerRequest) -> BillerResult:
        """Send a payment request to ElectroCo."""

        if self.api_version == "v1":
            return await self._pay_v1(request)

        return await self._pay_v2(request)

    async def _pay_v1(self, request: BillerRequest) -> BillerResult:
        """Send a v1 payment request."""
        payload = {
            "paylink_reference": request.payment_ref,
            "meter_number": request.customer_identifier,
            "amount": f"{request.amount:.2f}",
        }

        async with httpx.AsyncClient(
            timeout=None,
            transport=self.transport,
        ) as client:
            response = await client.post(
                f"{self.base_url}/v1/payments",
                json=payload,
            )

        return self._parse_response(request.payment_ref, response)

    async def _pay_v2(self, request: BillerRequest) -> BillerResult:
        """Send a v2 payment request with a signature header."""
        payload = {
            "client_reference": request.payment_ref,
            "meter_id": request.customer_identifier,
            "amount_piasters": self._to_piasters(request.amount),
        }

        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        signature = self._signature(body)

        async with httpx.AsyncClient(
            timeout=None,
            transport=self.transport,
        ) as client:
            response = await client.post(
                f"{self.base_url}/v2/payments",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Signature": signature,
                },
            )

        return self._parse_response(request.payment_ref, response)

    def _translate_inquiry(
        self,
        payment_ref: str,
        response: httpx.Response,
    ) -> BillerInquiry | BillerResult:
        """Translate an ElectroCo inquiry response into inquiry details or a result."""
        try:
            data = response.json()
        except ValueError:
            logger.warning(
                "ElectroCo returned a non-JSON inquiry response: payment_ref=%s",
                payment_ref,
            )
            return self._unknown(payment_ref, "Invalid ElectroCo response.")

        if not isinstance(data, dict):
            return self._unknown(payment_ref, "Unrecognized ElectroCo response.")

        if data.get(INQUIRY_STATUS_FIELD) == INQUIRY_FOUND_STATUS:
            raw_amount = data.get(INQUIRY_BILL_AMOUNT_FIELD)
            if isinstance(raw_amount, str):
                try:
                    amount = Decimal(raw_amount)
                except InvalidOperation:
                    amount = None
                if amount is not None and amount.is_finite():
                    customer_name = data.get("customer_name")
                    currency = data.get("currency")
                    return BillerInquiry(
                        amount=amount,
                        customer_name=(
                            customer_name.strip()
                            if isinstance(customer_name, str) and customer_name.strip()
                            else None
                        ),
                        currency=(
                            currency.strip().upper()
                            if isinstance(currency, str) and currency.strip()
                            else None
                        ),
                    )
            return self._unknown(payment_ref, "Invalid ElectroCo inquiry amount.")

        error = data.get("error")
        if isinstance(error, dict) and isinstance(error.get("code"), str):
            code = error["code"]
            biller_message = error.get("message")
            reason = REASONS.get(code)
            if reason is None:
                reason = biller_message if isinstance(biller_message, str) else "Inquiry failed."
            return BillerResult(
                payment_ref=payment_ref,
                status=BillerStatus.FAILED,
                error_code=code,
                reason=reason,
            )

        return self._unknown(payment_ref, "Unrecognized ElectroCo response.")

    def _parse_response(
        self,
        payment_ref: str,
        response: httpx.Response,
    ) -> BillerResult:
        """Parse and translate an ElectroCo response."""
        try:
            data = response.json()
        except ValueError:
            logger.warning(
                "ElectroCo returned a non-JSON response: payment_ref=%s",
                payment_ref,
            )
            return self._unknown(payment_ref, "Invalid ElectroCo response.")

        return self._translate_response(payment_ref, data)

    @staticmethod
    def _unknown(payment_ref: str, reason: str) -> BillerResult:
        """Build an UNKNOWN result."""
        return BillerResult(
            payment_ref=payment_ref,
            status=BillerStatus.UNKNOWN,
            reason=reason,
        )

    @staticmethod
    def _translate_response(
        payment_ref: str,
        data: object,
    ) -> BillerResult:
        """Translate ElectroCo responses into standardized results."""
        if not isinstance(data, dict):
            return ElectroCoAdapter._unknown(
                payment_ref,
                "Unrecognized ElectroCo response.",
            )

        if data.get("status") == "SUCCESS" and isinstance(data.get("biller_reference"), str):
            return BillerResult(
                payment_ref=payment_ref,
                status=BillerStatus.SUCCESS,
                biller_ref=data["biller_reference"],
            )

        error = data.get("error")

        if isinstance(error, dict) and isinstance(error.get("code"), str):
            code = error["code"]
            biller_message = error.get("message")

            reason = REASONS.get(code)

            if reason is None:
                reason = biller_message if isinstance(biller_message, str) else "Payment failed."

            return BillerResult(
                payment_ref=payment_ref,
                status=BillerStatus.FAILED,
                error_code=code,
                reason=reason,
            )

        return ElectroCoAdapter._unknown(
            payment_ref,
            "Unrecognized ElectroCo response.",
        )
