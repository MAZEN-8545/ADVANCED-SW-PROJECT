
from pathlib import Path
from typing import Any

import yaml


DEFAULT_CONFIG_PATH = (
    Path(__file__).resolve().parents[2] / "config" / "billers.yaml"
)


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load biller configuration from a YAML file."""
    config_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH

    with config_path.open("r", encoding="utf-8") as file:
        config = yaml.safe_load(file)

    if not isinstance(config, dict):
        raise ValueError(f"Invalid configuration file: {config_path}")

    return config
