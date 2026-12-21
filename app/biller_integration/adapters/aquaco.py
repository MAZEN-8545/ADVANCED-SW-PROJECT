from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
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

REASONS = {
    "WATER_METER_UNKNOWN": "The water meter number does not exist.",
    "WATER_AMOUNT_EXCEEDED": "The payment amount exceeds the bill amount.",
    "WATER_ACCOUNT_BLOCKED": "This water account cannot accept payments.",
    "WATER_ALREADY_PAID": "This water bill has already been paid.",
    "WATER_SYSTEM_ERROR": "AquaCo is currently unavailable. Please try again later.",
}


class AquaCoAdapter(BillerAdapter):
    """Adapter for AquaCo SOAP-style XML API."""

    def __init__(
        self,
        base_url: str,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
        callback_url: str | None = None,
    ) -> None:
        super().__init__(timeout_s, callback_url)
        self.base_url = base_url.rstrip("/")
        self.transport = transport

    async def _inquire(self, service: PayableService) -> BillerInquiry | BillerResult:
        """Inquire the AquaCo bill amount with an XML POST."""
        root = ET.Element("InquiryRequest")
        ET.SubElement(root, "PayLinkReference").text = service.service_id
        ET.SubElement(root, "WaterMeterNo").text = service.customer_identifier

        payload = ET.tostring(root, encoding="utf-8")

        async with httpx.AsyncClient(
            timeout=None,
            transport=self.transport,
        ) as client:
            response = await client.post(
                f"{self.base_url}/soap/inquiry",
                content=payload,
                headers={"Content-Type": "text/xml"},
            )

        return self._translate_inquiry(service.service_id, response.content)

    async def _pay(self, request: BillerRequest) -> BillerResult:
        """Send an XML payment request to AquaCo."""
        root = ET.Element("PaymentRequest")
        ET.SubElement(root, "PayLinkReference").text = request.payment_ref
        ET.SubElement(root, "WaterMeterNo").text = request.customer_identifier
        ET.SubElement(root, "PaidValue").text = f"{request.amount:.2f}"

        payload = ET.tostring(root, encoding="utf-8")

        async with httpx.AsyncClient(
            timeout=None,
            transport=self.transport,
        ) as client:
            response = await client.post(
                f"{self.base_url}/soap/payment",
                content=payload,
                headers={"Content-Type": "text/xml"},
            )

        return self._translate_response(request.payment_ref, response.content)

    @staticmethod
    def _translate_inquiry(
        payment_ref: str,
        content: bytes,
    ) -> BillerInquiry | BillerResult:
        """Translate an AquaCo inquiry response into inquiry details or a result."""
        try:
            root = ET.fromstring(content)
        except ET.ParseError:
            logger.warning("Invalid AquaCo XML inquiry: payment_ref=%s", payment_ref)
            return BillerResult(
                payment_ref=payment_ref,
                status=BillerStatus.UNKNOWN,
                reason="Invalid AquaCo XML response.",
            )

        result = root.findtext(".//Result")
        if result == "FOUND":
            raw_amount = root.findtext(".//BillAmount")
            if raw_amount:
                try:
                    amount = Decimal(raw_amount)
                except InvalidOperation:
                    amount = None
                if amount is not None and amount.is_finite():
                    customer_name = root.findtext(".//CustomerName")
                    currency = root.findtext(".//Currency")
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
            return BillerResult(
                payment_ref=payment_ref,
                status=BillerStatus.UNKNOWN,
                reason="Invalid AquaCo inquiry amount.",
            )

        error_code = root.findtext(".//ErrorCode")
        message = root.findtext(".//Message")
        if error_code:
            return BillerResult(
                payment_ref=payment_ref,
                status=BillerStatus.FAILED,
                error_code=error_code,
                reason=REASONS.get(error_code) or message or "Inquiry failed.",
            )

        return BillerResult(
            payment_ref=payment_ref,
            status=BillerStatus.UNKNOWN,
            reason="Unrecognized AquaCo response.",
        )

    @staticmethod
    def _translate_response(
        payment_ref: str,
        content: bytes,
    ) -> BillerResult:
        """Translate AquaCo XML responses into common results."""
        try:
            root = ET.fromstring(content)
        except ET.ParseError:
            logger.warning("Invalid AquaCo XML: payment_ref=%s", payment_ref)
            return BillerResult(
                payment_ref=payment_ref,
                status=BillerStatus.UNKNOWN,
                reason="Invalid AquaCo XML response.",
            )

        result = root.findtext(".//Result")
        biller_ref = root.findtext(".//BillerReference")
        error_code = root.findtext(".//ErrorCode")
        message = root.findtext(".//Message")

        if result == "SUCCESS" and biller_ref:
            return BillerResult(
                payment_ref=payment_ref,
                status=BillerStatus.SUCCESS,
                biller_ref=biller_ref,
            )

        if error_code:
            return BillerResult(
                payment_ref=payment_ref,
                status=BillerStatus.FAILED,
                error_code=error_code,
                reason=REASONS.get(error_code) or message or "Payment failed.",
            )

        return BillerResult(
            payment_ref=payment_ref,
            status=BillerStatus.UNKNOWN,
            reason="Unrecognized AquaCo response.",
        )
