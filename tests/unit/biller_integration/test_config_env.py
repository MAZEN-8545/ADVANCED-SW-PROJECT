from pathlib import Path

import yaml

from app.biller_integration.config import DEFAULT_CONFIG_PATH, load_config
from app.biller_integration.factory import _REGISTRY, get_adapter

REPO_ROOT = Path(__file__).resolve().parents[3]


def _default_config():
    with DEFAULT_CONFIG_PATH.open("r", encoding="utf-8") as file:
        return yaml.safe_load(file)


def test_default_config_has_no_localhost_urls():
    config = _default_config()
    urls = [config["callback_base_url"]]
    for biller_config in config["billers"].values():
        urls.append(biller_config["base_url"])

    for url in urls:
        assert "localhost" not in url
        assert "127.0.0.1" not in url


def test_every_registered_biller_has_config_entry():
    config = _default_config()
    assert set(_REGISTRY).issubset(config["billers"].keys())


def test_default_config_has_callback_base_url():
    config = _default_config()
    assert config["callback_base_url"] == "http://paylink:8000"
    topupnet = get_adapter("TOPUPNET", config)
    assert topupnet.callback_url == "http://paylink:8000/api/callbacks/topupnet"


def test_billers_config_env_overrides_path(monkeypatch, tmp_path):
    custom = tmp_path / "custom.yaml"
    custom.write_text(
        yaml.safe_dump(
            {
                "callback_base_url": "http://custom-paylink:8000",
                "billers": {
                    "ELECTROCO": {"base_url": "http://custom-electroco:9001"},
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("BILLERS_CONFIG", str(custom))

    config = load_config()

    assert config["callback_base_url"] == "http://custom-paylink:8000"
    assert config["billers"]["ELECTROCO"]["base_url"] == "http://custom-electroco:9001"


def test_explicit_path_takes_precedence_over_env(monkeypatch, tmp_path):
    custom = tmp_path / "custom.yaml"
    custom.write_text(yaml.safe_dump({"billers": {"AQUACO": {}}}), encoding="utf-8")
    monkeypatch.setenv("BILLERS_CONFIG", str(tmp_path / "missing.yaml"))

    config = load_config(custom)

    assert "AQUACO" in config["billers"]


def test_local_config_uses_localhost_and_is_loadable():
    local_path = REPO_ROOT / "config" / "billers.local.yaml"
    config = load_config(local_path)

    assert config["callback_base_url"] == "http://localhost:8000"
    for biller_code in _REGISTRY:
        adapter = get_adapter(biller_code, config)
        assert adapter.base_url.startswith("http://localhost:")
    assert get_adapter("TOPUPNET", config).callback_url == (
        "http://localhost:8000/api/callbacks/topupnet"
    )
