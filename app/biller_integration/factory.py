from collections.abc import Mapping
from typing import Any

from app.biller_integration.adapters.aquaco import AquaCoAdapter
from app.biller_integration.adapters.electroco import ElectroCoAdapter
from app.biller_integration.adapters.topupnet import TopUpNetAdapter
from app.biller_integration.base import BillerAdapter

_REGISTRY: dict[str, type[BillerAdapter]] = {
    "ELECTROCO": ElectroCoAdapter,
    "AQUACO": AquaCoAdapter,
    "TOPUPNET": TopUpNetAdapter,
}


def is_biller_supported(biller_code: str) -> bool:
    """True when an integration adapter is registered for the biller code."""
    return biller_code.strip().upper() in _REGISTRY


def get_adapter(
    biller_code: str,
    config: Mapping[str, Any],
    *,
    transport: object | None = None,
) -> BillerAdapter:
    """Create the configured adapter for a biller.

    Adding a biller means one adapter file, one ``_REGISTRY`` entry, one
    ``config/billers.yaml`` entry and (if it is priced) one fee rule in
    ``config/business_rules.yaml`` or runtime fee configuration (hard case 8).
    ``callback_url`` is derived generically from ``callback_base_url`` (or read
    from the biller entry), and ``transport`` exists only so tests can route the
    adapter to an in-process mock server.
    """
    adapter_class = _REGISTRY.get(biller_code)
    if adapter_class is None:
        raise ValueError(f"Unknown biller code: {biller_code}")

    billers = config.get("billers")
    if not isinstance(billers, dict):
        raise ValueError(f"Missing or invalid configuration for biller: {biller_code}")
    biller_config = billers.get(biller_code)
    if (
        not isinstance(biller_config, dict)
        or not isinstance(biller_config.get("base_url"), str)
        or not biller_config["base_url"].strip()
    ):
        raise ValueError(f"Missing or invalid configuration for biller: {biller_code}")

    kwargs = {
        "base_url": biller_config["base_url"],
        "timeout_s": biller_config.get("timeout_s", 10.0),
    }
    if transport is not None:
        kwargs["transport"] = transport
    callback_url = biller_config.get("callback_url")
    if callback_url is None:
        callback_base_url = config.get("callback_base_url")
        if isinstance(callback_base_url, str) and callback_base_url.strip():
            callback_url = (
                f"{callback_base_url.strip().rstrip('/')}/api/callbacks/{biller_code.lower()}"
            )
    if callback_url is not None:
        if not isinstance(callback_url, str) or not callback_url.strip():
            raise ValueError(f"Invalid callback_url for biller: {biller_code}")
        kwargs["callback_url"] = callback_url.strip()
    return adapter_class(**kwargs)
