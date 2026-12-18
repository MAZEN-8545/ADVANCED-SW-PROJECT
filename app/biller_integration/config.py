import os
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "billers.yaml"
OVERRIDABLE_FIELDS = ("base_url", "callback_url", "callback_secret")


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load biller configuration from a YAML file.

    Precedence: explicit ``path`` argument, then the ``BILLERS_CONFIG``
    environment variable, then the packaged default YAML. Container deployments
    can also set ``PAYLINK_BILLER_<CODE>_BASE_URL`` (and the optional
    ``_CALLBACK_URL`` / ``_CALLBACK_SECRET``) so the same YAML works locally and
    in compose, where billers are reached by service name instead of localhost.
    """
    if path is not None:
        config_path = Path(path)
    else:
        env_path = os.environ.get("BILLERS_CONFIG", "").strip()
        config_path = Path(env_path) if env_path else DEFAULT_CONFIG_PATH

    with config_path.open("r", encoding="utf-8") as file:
        config = yaml.safe_load(file)

    if not isinstance(config, dict):
        raise ValueError(f"Invalid configuration file: {config_path}")

    _apply_environment_overrides(config)
    return config


def _apply_environment_overrides(config: dict[str, Any]) -> None:
    """Apply ``PAYLINK_BILLER_<CODE>_<FIELD>`` overrides in place."""
    billers = config.get("billers")
    if not isinstance(billers, dict):
        return
    for code, settings in billers.items():
        if not isinstance(settings, dict):
            continue
        prefix = f"PAYLINK_BILLER_{str(code).upper()}_"
        for field in OVERRIDABLE_FIELDS:
            value = os.environ.get(prefix + field.upper())
            if value:
                settings[field] = value
