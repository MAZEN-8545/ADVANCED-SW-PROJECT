import json
import logging
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

import httpx

from app.biller_integration.base import (
    BillerAdapter,
    BillerInquiry,
    BillerRequest,
    BillerResult,
    BillerStatus,
)

logger = logging.getLogger(__name__)

# Inquiry codes the customer can act on (422); everything else stays UNKNOWN (502/504).
REFUSAL_CODES = frozenset({"METER_NOT_FOUND", "ALREADY_PAID"})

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

    async def _pay(self, request: BillerRequest) -> BillerResult:
        """Send a payment request to ElectroCo."""

        if self.api_version == "v1":
            return await self._pay_v1(request)

        return await self._pay_v2(request)

    async def inquire(self, customer_identifier: str) -> BillerInquiry:
        """Read the current bill amount for a meter number (v1 inquiry endpoint)."""
        meter = quote(customer_identifier, safe="")
        async with httpx.AsyncClient(
            timeout=None,
            transport=self.transport,
        ) as client:
            response = await client.get(f"{self.base_url}/v1/inquiries/{meter}")
        return self._translate_inquiry(response)

    @staticmethod
    def _translate_inquiry(response: httpx.Response) -> BillerInquiry:
        """Translate an inquiry reply; refusals the customer can fix become FAILED."""
        try:
            data = response.json()
        except ValueError:
            return BillerInquiry(BillerStatus.UNKNOWN, reason="invalid ElectroCo inquiry response")
        if not isinstance(data, dict):
            return BillerInquiry(BillerStatus.UNKNOWN, reason="invalid ElectroCo inquiry response")

        error = data.get("error")
        if isinstance(error, dict):
            code = error.get("code")
            reason = REASONS.get(code) or error.get("message") or "ElectroCo refused the inquiry."
            status = BillerStatus.FAILED if code in REFUSAL_CODES else BillerStatus.UNKNOWN
            return BillerInquiry(status, error_code=code, reason=reason)

        if response.status_code == 200 and data.get("status") == "FOUND":
            try:
                amount = Decimal(str(data["bill_amount"]))
            except (KeyError, InvalidOperation, TypeError):
                return BillerInquiry(BillerStatus.UNKNOWN, reason="invalid bill amount")
            if amount <= 0:
                return BillerInquiry(BillerStatus.UNKNOWN, reason="invalid bill amount")
            return BillerInquiry(BillerStatus.SUCCESS, amount=amount)

        return BillerInquiry(BillerStatus.UNKNOWN, reason="unrecognized ElectroCo inquiry response")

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
