"""BillerPort implementation dispatching by biller code through the factory."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from app.biller_integration import factory
from app.biller_integration.base import BillerInquiry, BillerRequest, BillerResult, BillerStatus
from app.biller_integration.callbacks import (
    CALLBACK_SIGNATURE_HEADER,
    verify_callback_signature,
)
from app.payment_processing.contracts import InquiryRefused, PayableService


def get_adapter(
    biller_code: str,
    config: Mapping[str, Any],
    *,
    transport: object | None = None,
):
    """Resolve the configured adapter for a biller code."""
    if transport is None:
        return factory.get_adapter(biller_code, config)
    return factory.get_adapter(biller_code, config, transport=transport)


class BillerGateway:
    """Implement BillerPort by dispatching every operation by biller code."""

    def __init__(
        self,
        config: Mapping[str, Any],
        environ: Mapping[str, str] | None = None,
        *,
        transport: object | None = None,
    ) -> None:
        if not isinstance(config, Mapping):
            raise ValueError("biller configuration must be a mapping")
        self.config = config
        self.environ = environ
        self._transport = transport
        self._adapters: dict[str, Any] = {}

    def _adapter(self, biller_code: str):
        key = biller_code.strip().upper()
        adapter = self._adapters.get(key)
        if adapter is None:
            if self._transport is None:
                adapter = get_adapter(key, self.config)
            else:
                adapter = get_adapter(key, self.config, transport=self._transport)
            self._adapters[key] = adapter
        return adapter

    def _environment(self) -> Mapping[str, str]:
        return self.environ if self.environ is not None else os.environ

    def supports_biller(self, biller_code: str) -> bool:
        """Report whether an integration adapter exists for this biller code."""
        return factory.is_biller_supported(biller_code)

    @staticmethod
    def _case_get(mapping: object, key: str) -> Any:
        if not isinstance(mapping, Mapping):
            return None
        if key in mapping:
            return mapping[key]
        target = key.lower()
        for candidate, value in mapping.items():
            if isinstance(candidate, str) and candidate.lower() == target:
                return value
        return None

    @staticmethod
    def _secret_value(value: object) -> str | None:
        get_secret = getattr(value, "get_secret_value", None)
        if callable(get_secret):
            value = get_secret()
        if isinstance(value, str) and value.strip():
            return value
        return None

    def _callback_secret(self, biller_code: str) -> str | None:
        """Resolve a per-biller callback secret from config or environment."""
        billers = self._case_get(self.config, "billers")
        biller_config = self._case_get(billers, biller_code)
        if isinstance(biller_config, Mapping):
            for key in (
                "callback_secret",
                "callback_signing_secret",
                "hmac_secret",
                "shared_secret",
            ):
                secret = self._secret_value(self._case_get(biller_config, key))
                if secret is not None:
                    return secret
            callback_config = self._case_get(biller_config, "callback")
            if isinstance(callback_config, Mapping):
                for key in ("secret", "callback_secret", "signing_secret"):
                    secret = self._secret_value(self._case_get(callback_config, key))
                    if secret is not None:
                        return secret
            env_name = self._case_get(biller_config, "callback_secret_env")
            if isinstance(env_name, str) and env_name.strip():
                secret = self._secret_value(self._environment().get(env_name))
                if secret is not None:
                    return secret

        for container_key in (
            "callback_secrets",
            "callback_secret",
            "biller_callback_secrets",
            "callbacks",
        ):
            container = self._case_get(self.config, container_key)
            entry = self._case_get(container, biller_code)
            if isinstance(entry, Mapping):
                entry = self._case_get(entry, "secret") or self._case_get(entry, "callback_secret")
            secret = self._secret_value(entry)
            if secret is not None:
                return secret

        env_code = "".join(
            character if character.isalnum() else "_" for character in biller_code.upper()
        )
        names = (
            f"{env_code}_CALLBACK_SECRET",
            f"{env_code}_CALLBACK_SIGNING_SECRET",
            f"{env_code}_SHARED_SECRET",
            f"CALLBACK_SECRET_{env_code}",
            f"CALLBACK_SIGNING_SECRET_{env_code}",
            f"PAYLINK_{env_code}_CALLBACK_SECRET",
            f"PAYLINK_CALLBACK_SECRET_{env_code}",
            f"BILLER_{env_code}_CALLBACK_SECRET",
        )
        environment = self._environment()
        for name in names:
            secret = self._secret_value(environment.get(name))
            if secret is not None:
                return secret

        for name in ("CALLBACK_SECRETS", "BILLER_CALLBACK_SECRETS"):
            raw = environment.get(name)
            if not raw:
                continue
            try:
                mapping = json.loads(raw)
            except ValueError:
                continue
            secret = self._secret_value(self._case_get(mapping, biller_code))
            if secret is not None:
                return secret
        return None

    async def inquire(self, service: PayableService) -> BillerInquiry | Decimal:
        """Dispatch inquiry for the service's biller."""
        adapter = self._adapter(service.biller_code)
        result = await adapter.inquire(service)
        if isinstance(result, BillerResult):
            if result.status is BillerStatus.FAILED:
                raise InquiryRefused(result.reason or "the biller refused the inquiry")
            raise RuntimeError(result.reason or "biller inquiry unavailable")
        return result

    async def pay(self, biller_code: str, request: BillerRequest) -> BillerResult:
        """Dispatch payment for the biller code."""
        return await self._adapter(biller_code).pay(request)

    async def query_status(self, biller_code: str, reference: str) -> BillerResult:
        """Re-send the same payment_ref through pay() to recover its original result.

        Idempotent because billers replay the original result for a known
        reference without paying twice, but NOT strictly read-only: if the
        biller never received the original request, this resend executes it.
        """
        adapter = self._adapter(biller_code)
        request = BillerRequest(
            payment_ref=reference,
            customer_identifier=reference,
            amount=Decimal("0.00"),
        )
        return await adapter.pay(request)

    async def verify_callback(
        self,
        biller_code: str,
        headers: Mapping[str, str],
        body: bytes,
    ) -> bool:
        """Verify the raw callback body HMAC in constant time."""
        # Tolerate callers passing body before headers while keeping the port order.
        if isinstance(headers, bytes | bytearray) and isinstance(body, Mapping):
            headers, body = body, headers  # type: ignore[assignment]
        if not isinstance(headers, Mapping) or not isinstance(body, bytes | bytearray):
            return False

        secret = self._callback_secret(biller_code)
        if secret is None:
            return False

        signature: str | None = None
        for key, value in getattr(headers, "items", lambda: ())():
            if (
                isinstance(key, str)
                and key.lower() == CALLBACK_SIGNATURE_HEADER
                and isinstance(value, str)
            ):
                signature = value
                break
        if not signature:
            return False
        return verify_callback_signature(secret, bytes(body), signature)
