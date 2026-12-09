import logging

import httpx

from app.biller_integration.base import (
    BillerAdapter,
    BillerRequest,
    BillerResult,
    BillerStatus,
)

logger = logging.getLogger(__name__)

REASONS = {
    "METER_NOT_FOUND": "The electricity meter number does not exist or is not registered.",
    "ALREADY_PAID": "This bill has already been paid.",
    "AMOUNT_MISMATCH": "The payment amount does not match the bill amount.",
    "SERVICE_UNAVAILABLE": "The electricity service is currently unavailable. Please try again later.",
}


class ElectroCoAdapter(BillerAdapter):
    """Adapter for ElectroCo REST API v1."""

    def __init__(
        self,
        base_url: str,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(timeout_s)
        self.base_url = base_url.rstrip("/")
        self.transport = transport

    async def _pay(self, request: BillerRequest) -> BillerResult:
        """Send a payment request to ElectroCo."""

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

        try:
            data = response.json()
        except ValueError:
            logger.warning(
                "ElectroCo returned a non-JSON response: payment_ref=%s",
                request.payment_ref,
            )
            return self._unknown(
                request.payment_ref,
                "Invalid ElectroCo response.",
            )

        return self._translate_response(request.payment_ref, data)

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

        # Successful payment
        if (
            data.get("status") == "SUCCESS"
            and isinstance(data.get("biller_reference"), str)
        ):
            return BillerResult(
                payment_ref=payment_ref,
                status=BillerStatus.SUCCESS,
                biller_ref=data["biller_reference"],
            )

        # Failed payment
        error = data.get("error")

        if isinstance(error, dict) and isinstance(error.get("code"), str):
            code = error["code"]
            biller_message = error.get("message")

            reason = REASONS.get(code)

            if reason is None:
                reason = (
                    biller_message
                    if isinstance(biller_message, str)
                    else "Payment failed."
                )

            return BillerResult(
                payment_ref=payment_ref,
                status=BillerStatus.FAILED,
                error_code=code,
                reason=reason,
            )

        # Unknown or unexpected response
        return ElectroCoAdapter._unknown(
            payment_ref,
            "Unrecognized ElectroCo response.",
        )