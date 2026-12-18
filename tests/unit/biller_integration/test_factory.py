import pytest

from app.biller_integration.adapters.aquaco import AquaCoAdapter
from app.biller_integration.adapters.electroco import ElectroCoAdapter
from app.biller_integration.config import load_config
from app.biller_integration.factory import _REGISTRY, get_adapter


@pytest.fixture
def config():
    return {
        "billers": {
            "ELECTROCO": {
                "base_url": "http://electroco.test",
                "timeout_s": 5.0,
            },
            "AQUACO": {
                "base_url": "http://aquaco.test",
                "timeout_s": 7.0,
            },
        }
    }


def test_picks_electroco(config):
    adapter = get_adapter("ELECTROCO", config)
    assert isinstance(adapter, ElectroCoAdapter)


def test_picks_aquaco(config):
    adapter = get_adapter("AQUACO", config)
    assert isinstance(adapter, AquaCoAdapter)


def test_reads_timeout_from_config(config):
    adapter = get_adapter("AQUACO", config)
    assert adapter.timeout_s == 7.0


def test_default_timeout_is_10_seconds():
    config = {"billers": {"ELECTROCO": {"base_url": "http://electroco.test"}}}

    adapter = get_adapter("ELECTROCO", config)
    assert adapter.timeout_s == 10.0


def test_base_url_comes_from_config(config):
    adapter = get_adapter("ELECTROCO", config)
    assert adapter.base_url == "http://electroco.test"


def test_unknown_biller_raises_value_error(config):
    with pytest.raises(ValueError, match="Unknown biller code"):
        get_adapter("UNKNOWN", config)


def test_registered_biller_without_config_raises_value_error():
    with pytest.raises(ValueError, match="Missing or invalid configuration"):
        get_adapter("ELECTROCO", {"billers": {}})


def test_missing_billers_section_raises_value_error():
    with pytest.raises(ValueError, match="Missing or invalid configuration"):
        get_adapter("ELECTROCO", {})


def test_topupnet_uses_configured_base_url_and_optional_callback_url():
    adapter = get_adapter(
        "TOPUPNET", {"billers": {"TOPUPNET": {"base_url": "http://topupnet.test"}}}
    )
    assert adapter.base_url == "http://topupnet.test"
    assert adapter.callback_url is None


def test_topupnet_callback_url_config_is_validated():
    with pytest.raises(ValueError, match="Invalid callback_url"):
        get_adapter(
            "TOPUPNET",
            {"billers": {"TOPUPNET": {"base_url": "http://topupnet.test", "callback_url": "  "}}},
        )


def test_real_yaml_builds_every_registered_biller():
    config = load_config()

    for biller_code in _REGISTRY:
        adapter = get_adapter(biller_code, config)
        assert isinstance(adapter, _REGISTRY[biller_code])
        assert adapter.base_url
    topupnet = get_adapter("TOPUPNET", config)
    expected_callback = f"{config['callback_base_url'].rstrip('/')}/api/callbacks/topupnet"
    assert topupnet.callback_url == expected_callback


def test_topupnet_callback_url_built_from_callback_base_url():
    adapter = get_adapter(
        "TOPUPNET",
        {
            "callback_base_url": "http://paylink:8000/",
            "billers": {"TOPUPNET": {"base_url": "http://topupnet:9003"}},
        },
    )
    assert adapter.callback_url == "http://paylink:8000/api/callbacks/topupnet"
