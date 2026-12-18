import os
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "billers.yaml"


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load biller configuration from a YAML file.

    Precedence: explicit ``path`` argument, then the ``BILLERS_CONFIG``
    environment variable, then the packaged default YAML.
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

    return config
