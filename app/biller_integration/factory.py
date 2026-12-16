from app.biller_integration.adapters.aquaco import AquaCoAdapter
from app.biller_integration.adapters.electroco import ElectroCoAdapter
from app.biller_integration.adapters.topupnet import TopUpNetAdapter
from app.biller_integration.base import BillerAdapter

_REGISTRY: dict[str, type[BillerAdapter]] = {
    "ELECTROCO": ElectroCoAdapter,
    "AQUACO": AquaCoAdapter,
    "TOPUPNET": TopUpNetAdapter,
}


def get_adapter(biller_code: str, config: dict) -> BillerAdapter:
    """Create the configured adapter for a biller."""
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

    return adapter_class(
        base_url=biller_config["base_url"],
        timeout_s=biller_config.get("timeout_s", 10.0),
    )
