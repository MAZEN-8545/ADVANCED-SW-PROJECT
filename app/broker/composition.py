"""Composition helpers for the optional RabbitMQ bridge."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from app.payment_processing.contracts import NotificationPort

from .config import BrokerSettings
from .notifications import NotificationBrokerConsumerWorker, NotificationOutboxRelay
from .rabbitmq import RabbitMQBroker


@dataclass(frozen=True)
class BrokerRuntime:
    """Broker workers and their independent RabbitMQ connections for one process."""

    settings: BrokerSettings
    relay: NotificationOutboxRelay
    consumer: NotificationBrokerConsumerWorker

    def close(self) -> None:
        self.relay.close()
        self.consumer.close()


def build_broker_runtime(
    sessions: sessionmaker[Session],
    notifications: NotificationPort,
    settings: BrokerSettings | None = None,
) -> BrokerRuntime:
    """Create relay and consumer workers without opening connections yet."""
    resolved = settings if settings is not None else BrokerSettings.from_env()
    relay = NotificationOutboxRelay(sessions, RabbitMQBroker(resolved), resolved)
    consumer = NotificationBrokerConsumerWorker(
        sessions,
        notifications,
        RabbitMQBroker(resolved),
        resolved,
    )
    return BrokerRuntime(settings=resolved, relay=relay, consumer=consumer)
