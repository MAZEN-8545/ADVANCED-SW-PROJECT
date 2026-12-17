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
    "INVALID_PHONE": "رقم الهاتف المقدم غير صالح.",
    "INVALID_AMOUNT": "مبلغ الشحن غير صالح أو غير مدعوم.",
    "SERVICE_UNAVAILABLE": "خدمة توب أب نت غير متاحة حالياً. يرجى المحاولة مرة أخرى لاحقاً.",
}


class TopUpNetAdapter(BillerAdapter):
    """Adapter for TopUpNet asynchronous REST API."""

    def __init__(
        self,
        base_url: str,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
        callback_url: str | None = None,
    ) -> None:
        super().__init__(timeout_s)
        self.base_url = base_url.rstrip("/")
        self.transport = transport
        self.callback_url = callback_url

    async def _pay(self, request: BillerRequest) -> BillerResult:
        """Submit a recharge and translate the initial response."""
        callback_url = (request.callback_url or "").strip() or (self.callback_url or "").strip()
        if not callback_url:
            return BillerResult(
                request.payment_ref,
                BillerStatus.FAILED,
                error_code="MISSING_CALLBACK_URL",
                reason="A callback URL is required to receive the recharge result.",
            )
        payload = {
            "paylink_reference": request.payment_ref,
            "phone_number": request.customer_identifier,
            "amount": f"{request.amount:.2f}",
            "currency": "EGP",
            "callback_url": callback_url,
        }
        async with httpx.AsyncClient(timeout=None, transport=self.transport) as client:
            response = await client.post(f"{self.base_url}/v1/recharges", json=payload)
        return self._translate(request.payment_ref, response)

    @classmethod
    def _translate(cls, ref: str, response: httpx.Response) -> BillerResult:
        """Translate an HTTP response."""
        try:
            data = response.json()
        except ValueError:
            logger.warning("TopUpNet returned non-JSON: payment_ref=%s", ref)
            return cls._unknown(ref)
        if not isinstance(data, dict):
            return cls._unknown(ref)
        if data.get("status") == "ACCEPTED" and isinstance(data.get("biller_reference"), str):
            return BillerResult(ref, BillerStatus.PENDING, biller_ref=data["biller_reference"])
        error = data.get("error")
        if isinstance(error, dict) and error.get("code") in REASONS:
            code = error["code"]
            return BillerResult(ref, BillerStatus.FAILED, error_code=code, reason=REASONS[code])
        return cls._unknown(ref)

    @staticmethod
    def _unknown(ref: str) -> BillerResult:
        """Build an UNKNOWN result."""
        return BillerResult(
            ref, BillerStatus.UNKNOWN, reason="Unrecognized response from TopUpNet."
        )
