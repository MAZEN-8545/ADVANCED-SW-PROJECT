"""Broker environment settings validation and mapping."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.broker.config import BrokerSettings


def test_defaults_are_local_safe_and_disabled(monkeypatch):
    for name in list(BrokerSettings.model_fields):
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.delenv("BROKER_ENABLED", raising=False)

    settings = BrokerSettings.from_env()

    assert settings.enabled is False
    assert settings.url == "amqp://guest:guest@localhost:5672/%2F"
    assert settings.exchange == "paylink.events"
    assert settings.notification_routing_key == "payment.notification.requested"
    assert settings.notification_queue == "paylink.notifications"
    assert settings.dead_letter_queue == "paylink.notifications.dlq"
    assert settings.publish_retry_seconds == 5.0
    assert settings.consumer_max_retries == 3


@pytest.mark.parametrize("value", ["1", "true", "YES", "on"])
def test_broker_enabled_parses_truthy_values(monkeypatch, value):
    monkeypatch.setenv("BROKER_ENABLED", value)

    assert BrokerSettings.from_env().enabled is True


def test_env_overrides_topology_timing_and_numeric_values(monkeypatch):
    monkeypatch.setenv("BROKER_ENABLED", "true")
    monkeypatch.setenv("BROKER_URL", "amqp://paylink:secret@rabbitmq:5672/%2F")
    monkeypatch.setenv("BROKER_EXCHANGE", "events.test")
    monkeypatch.setenv("BROKER_NOTIFICATION_ROUTING_KEY", "events.notify")
    monkeypatch.setenv("BROKER_NOTIFICATION_QUEUE", "queue.notify")
    monkeypatch.setenv("BROKER_DLX", "dlx.test")
    monkeypatch.setenv("BROKER_DLQ_ROUTING_KEY", "dlq.notify")
    monkeypatch.setenv("BROKER_DLQ", "queue.dlq")
    monkeypatch.setenv("BROKER_WORKER_POLL_SECONDS", "0.25")
    monkeypatch.setenv("BROKER_BATCH_SIZE", "7")
    monkeypatch.setenv("BROKER_CLAIM_LEASE_SECONDS", "12")
    monkeypatch.setenv("BROKER_PUBLISH_RETRY_SECONDS", "2.5")
    monkeypatch.setenv("BROKER_CONSUMER_MAX_RETRIES", "4")
    monkeypatch.setenv("BROKER_PREFETCH_COUNT", "3")
    monkeypatch.setenv("BROKER_CONNECT_TIMEOUT_SECONDS", "1.5")

    settings = BrokerSettings.from_env()

    assert settings.enabled is True
    assert settings.url == "amqp://paylink:secret@rabbitmq:5672/%2F"
    assert settings.exchange == "events.test"
    assert settings.notification_routing_key == "events.notify"
    assert settings.notification_queue == "queue.notify"
    assert settings.dead_letter_exchange == "dlx.test"
    assert settings.dead_letter_routing_key == "dlq.notify"
    assert settings.dead_letter_queue == "queue.dlq"
    assert settings.worker_poll_seconds == 0.25
    assert settings.batch_size == 7
    assert settings.claim_lease_seconds == 12
    assert settings.publish_retry_seconds == 2.5
    assert settings.consumer_max_retries == 4
    assert settings.prefetch_count == 3
    assert settings.connect_timeout_seconds == 1.5


@pytest.mark.parametrize(
    "field",
    [
        "url",
        "exchange",
        "notification_routing_key",
        "notification_queue",
        "dead_letter_exchange",
        "dead_letter_routing_key",
        "dead_letter_queue",
    ],
)
def test_blank_names_are_rejected(field):
    with pytest.raises(ValidationError):
        BrokerSettings(**{field: "   "})


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("worker_poll_seconds", 0),
        ("batch_size", 0),
        ("claim_lease_seconds", 0),
        ("publish_retry_seconds", 0),
        ("consumer_max_retries", -1),
        ("prefetch_count", 0),
        ("connect_timeout_seconds", 0),
    ],
)
def test_non_positive_timing_and_sizes_are_rejected(field, value):
    with pytest.raises(ValidationError):
        BrokerSettings(**{field: value})
