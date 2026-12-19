"""Broker connection and worker settings loaded from the environment."""

from __future__ import annotations

import os

from pydantic import BaseModel, Field, field_validator


class BrokerSettings(BaseModel):
    """Validated RabbitMQ topology and worker timing settings."""

    enabled: bool = False
    url: str = "amqp://guest:guest@localhost:5672/%2F"
    exchange: str = "paylink.events"
    notification_routing_key: str = "payment.notification.requested"
    notification_queue: str = "paylink.notifications"
    dead_letter_exchange: str = "paylink.dlx"
    dead_letter_routing_key: str = "payment.notification.dead"
    dead_letter_queue: str = "paylink.notifications.dlq"
    worker_poll_seconds: float = Field(default=1.0, gt=0)
    batch_size: int = Field(default=20, gt=0)
    claim_lease_seconds: int = Field(default=30, gt=0)
    publish_retry_seconds: float = Field(default=5.0, gt=0)
    consumer_max_retries: int = Field(default=3, ge=0)
    prefetch_count: int = Field(default=20, gt=0)
    connect_timeout_seconds: float = Field(default=5.0, gt=0)

    @field_validator(
        "url",
        "exchange",
        "notification_routing_key",
        "notification_queue",
        "dead_letter_exchange",
        "dead_letter_routing_key",
        "dead_letter_queue",
    )
    @classmethod
    def non_empty(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("broker setting must not be empty")
        return trimmed

    @classmethod
    def from_env(cls) -> BrokerSettings:
        """Load Compose/CI overrides while keeping safe local defaults."""
        enabled = os.getenv("BROKER_ENABLED", "false").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        values: dict[str, object] = {"enabled": enabled}
        mappings = {
            "BROKER_URL": "url",
            "BROKER_EXCHANGE": "exchange",
            "BROKER_NOTIFICATION_ROUTING_KEY": "notification_routing_key",
            "BROKER_NOTIFICATION_QUEUE": "notification_queue",
            "BROKER_DLX": "dead_letter_exchange",
            "BROKER_DLQ_ROUTING_KEY": "dead_letter_routing_key",
            "BROKER_DLQ": "dead_letter_queue",
        }
        for env_name, field_name in mappings.items():
            value = os.getenv(env_name)
            if value is not None:
                values[field_name] = value
        numeric = {
            "BROKER_WORKER_POLL_SECONDS": ("worker_poll_seconds", float),
            "BROKER_BATCH_SIZE": ("batch_size", int),
            "BROKER_CLAIM_LEASE_SECONDS": ("claim_lease_seconds", int),
            "BROKER_PUBLISH_RETRY_SECONDS": ("publish_retry_seconds", float),
            "BROKER_CONSUMER_MAX_RETRIES": ("consumer_max_retries", int),
            "BROKER_PREFETCH_COUNT": ("prefetch_count", int),
            "BROKER_CONNECT_TIMEOUT_SECONDS": ("connect_timeout_seconds", float),
        }
        for env_name, (field_name, cast) in numeric.items():
            value = os.getenv(env_name)
            if value is not None:
                values[field_name] = cast(value)
        return cls.model_validate(values)
