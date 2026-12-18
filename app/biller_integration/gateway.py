"""BillerPort implementation: factory-built adapters plus callback authentication.

Payment Processing talks to this gateway; it never knows which biller speaks REST,
SOAP-style XML or asynchronous callbacks. Adding a biller means a new adapter, one
factory registry entry and one ``config/billers.yaml`` entry (hard case 8).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from app.biller_integration.base import (
    BillerAdapter,
    BillerRequest,
    BillerResult,
    BillerStatus,
)
from app.biller_integration.factory import get_adapter
from app.payment_processing.contracts import InquiryRefused, PayableService

logger = logging.getLogger(__name__)

CALLBACK_SIGNATURE_HEADER = "x-callback-signature"


def callback_signature(secret: str, body: bytes) -> str:
    """Hex HMAC-SHA256 of the exact callback bytes, shared with the mock billers."""
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _header(headers: Mapping[str, str], name: str) -> str | None:
    """Case-insensitive header lookup that works for Starlette Headers and plain dicts."""
    value = headers.get(name)
    if value is not None:
        return value
    for key, candidate in headers.items():
        if key.lower() == name:
            return candidate
    return None


class BillerGateway:
    """Composite ``BillerPort`` over the configured per-biller adapters."""

    def __init__(self, config: Mapping[str, Any], *, transport: object | None = None) -> None:
        if not isinstance(config, Mapping):
            raise ValueError("biller configuration must be a mapping")
        self._config = config
        self._transport = transport
        self._adapters: dict[str, BillerAdapter] = {}

    def _biller_config(self, biller_code: str) -> Mapping[str, Any]:
        billers = self._config.get("billers")
        if not isinstance(billers, Mapping):
            raise ValueError("biller configuration has no billers mapping")
        settings = billers.get(biller_code)
        if not isinstance(settings, Mapping):
            raise ValueError(f"Missing or invalid configuration for biller: {biller_code}")
        return settings

    def _adapter(self, biller_code: str) -> BillerAdapter:
        key = biller_code.strip().upper()
        adapter = self._adapters.get(key)
        if adapter is None:
            adapter = get_adapter(key, dict(self._config), transport=self._transport)
            self._adapters[key] = adapter
        return adapter

    async def inquire(self, service: PayableService) -> Decimal:
        """Return the biller's bill amount or raise ``InquiryRefused`` for a refusal."""
        result = await self._adapter(service.biller_code).inquire(service.customer_identifier)
        if result.status is BillerStatus.SUCCESS and result.amount is not None:
            return result.amount
        if result.status is BillerStatus.FAILED:
            raise InquiryRefused(result.reason or "the biller refused the inquiry")
        raise RuntimeError(result.reason or "biller inquiry unavailable")

    async def pay(self, biller_code: str, request: BillerRequest) -> BillerResult:
        """Delegate the payment call; a missing adapter never releases money."""
        try:
            adapter = self._adapter(biller_code)
        except ValueError:
            logger.error("No biller adapter configured for %r", biller_code)
            return BillerResult(
                request.payment_ref,
                BillerStatus.UNKNOWN,
                error_code="ADAPTER_NOT_CONFIGURED",
                reason="biller adapter is not configured",
            )
        return await adapter.pay(request)

    async def query_status(self, biller_code: str, reference: str) -> BillerResult:
        """Read-only status lookup; UNKNOWN leaves holds in place (A18)."""
        try:
            adapter = self._adapter(biller_code)
        except ValueError:
            return BillerResult(
                reference,
                BillerStatus.UNKNOWN,
                error_code="ADAPTER_NOT_CONFIGURED",
                reason="biller adapter is not configured",
            )
        return await adapter.status(reference)

    async def verify_callback(
        self, biller_code: str, headers: Mapping[str, str], body: bytes
    ) -> bool:
        """Verify ``X-Callback-Signature`` = HMAC-SHA256(body, configured callback_secret).

        Fails closed: no configured secret, no header or a bad signature returns False.
        """
        try:
            settings = self._biller_config(biller_code.strip().upper())
        except ValueError:
            return False
        secret = settings.get("callback_secret")
        if not isinstance(secret, str) or not secret:
            return False
        provided = _header(headers, CALLBACK_SIGNATURE_HEADER)
        if not provided:
            return False
        expected = callback_signature(secret, body)
        return hmac.compare_digest(expected, provided.strip().lower())
