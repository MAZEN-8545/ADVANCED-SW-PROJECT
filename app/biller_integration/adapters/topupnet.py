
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
    "INVALID_PHONE": "The supplied mobile phone number is invalid.",
    "INVALID_AMOUNT": "The recharge amount is invalid or unsupported.",
    "SERVICE_UNAVAILABLE": (
        "TopUpNet is currently unavailable. Please try again later."
    ),
}


class TopUpNetAdapter(BillerAdapter):
    """Adapter for TopUpNet asynchronous REST API."""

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
        """Submit a recharge and translate the initial response."""

        if not request.callback_url:
            return BillerResult(
                payment_ref=request.payment_ref,
                status=BillerStatus.FAILED,
                error_code="MISSING_CALLBACK_URL",
                reason="A callback URL is required to receive the recharge result.",
            )

        payload = {
            "paylink_reference": request.payment_ref,
            "phone_number": request.customer_identifier,
            "amount": f"{request.amount:.2f}",
            "currency": "EGP",
            "callback_url": request.callback_url,
        }

        async with httpx.AsyncClient(
            timeout=None,
            transport=self.transport,
        ) as client:
            response = await client.post(
                f"{self.base_url}/v1/recharges",
                json=payload,
            )

        try:
            data = response.json()
        except ValueError:
            logger.warning(
                "TopUpNet returned a non-JSON response: payment_ref=%s",
                request.payment_ref,
            )
            return self._unknown(request.payment_ref)

        if not isinstance(data, dict):
            return self._unknown(request.payment_ref)

        if (
            data.get("status") == "ACCEPTED"
            and isinstance(data.get("biller_reference"), str)
        ):
            return BillerResult(
                payment_ref=request.payment_ref,
                status=BillerStatus.PENDING,
                biller_ref=data["biller_reference"],
            )

        error = data.get("error")

        if isinstance(error, dict) and error.get("code") in REASONS:
            code = error["code"]

            return BillerResult(
                payment_ref=request.payment_ref,
                status=BillerStatus.FAILED,
                error_code=code,
                reason=REASONS[code],
            )

        return self._unknown(request.payment_ref)

    @staticmethod
    def _unknown(payment_ref: str) -> BillerResult:
        """Build an UNKNOWN result for an unrecognized response."""

        return BillerResult(
            payment_ref=payment_ref,
            status=BillerStatus.UNKNOWN,
            reason="Unrecognized response from TopUpNet.",
        )
