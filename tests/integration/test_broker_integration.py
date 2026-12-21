"""RabbitMQ transport integration test (opt-in).

Requires a reachable RabbitMQ broker configured through
``PAYLINK_TEST_BROKER_URL`` (for example the CI service or Compose RabbitMQ).
The test creates uniquely named queues/exchanges and cleans them up so it can
run against a disposable local broker.
"""

from __future__ import annotations

import os
import time
from datetime import UTC, datetime
from uuid import uuid4

import pika
import pytest

from app.broker.config import BrokerSettings
from app.broker.messages import (
    PAYMENT_NOTIFICATION_REQUESTED,
    MessageEnvelope,
    NotificationRequestedPayload,
)
from app.broker.protocol import BrokerDelivery
from app.broker.rabbitmq import RabbitMQBroker


@pytest.fixture
def broker_url() -> str:
    url = os.getenv("PAYLINK_TEST_BROKER_URL")
    if not url:
        pytest.skip("Set PAYLINK_TEST_BROKER_URL to run RabbitMQ broker integration tests")
    return url


def _receive_eventually(
    broker: RabbitMQBroker,
    queue: str,
    *,
    timeout: float = 5.0,
    interval: float = 0.05,
) -> BrokerDelivery | None:
    """Wait for asynchronous broker routing, such as dead-lettering, to complete."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        delivery = broker.receive(queue)
        if delivery is not None:
            return delivery
        time.sleep(interval)
    return broker.receive(queue)


def test_rabbitmq_round_trip_ack_and_dead_letter(broker_url):
    suffix = uuid4().hex
    settings = BrokerSettings(
        enabled=True,
        url=broker_url,
        exchange=f"paylink.test.events.{suffix}",
        notification_routing_key=f"payment.notification.requested.{suffix}",
        notification_queue=f"paylink.test.notifications.{suffix}",
        dead_letter_exchange=f"paylink.test.dlx.{suffix}",
        dead_letter_routing_key=f"payment.notification.dead.{suffix}",
        dead_letter_queue=f"paylink.test.notifications.dlq.{suffix}",
    )
    broker = RabbitMQBroker(settings)
    envelope = MessageEnvelope(
        id=uuid4(),
        type=PAYMENT_NOTIFICATION_REQUESTED,
        occurred_at=datetime(2026, 12, 19, 12, 0, tzinfo=UTC),
        payload=NotificationRequestedPayload(
            reference=uuid4(),
            recipient=uuid4(),
            kind="payment.completed",
            reason="biller confirmed",
        ),
    )
    try:
        broker.ensure_topology()
        broker.publish(
            envelope,
            settings.notification_routing_key,
            headers={"x-test": "yes"},
        )
        delivery = broker.receive(settings.notification_queue)
        assert delivery is not None
        assert delivery.message_id == envelope.id
        assert delivery.event_type == PAYMENT_NOTIFICATION_REQUESTED
        assert delivery.redelivered is False
        assert delivery.headers["schema_version"] == "1"
        assert delivery.headers["x-test"] == "yes"
        decoded = MessageEnvelope.from_json(delivery.body)
        assert decoded == envelope
        broker.ack(delivery)
        assert broker.receive(settings.notification_queue) is None

        broker.publish(envelope, settings.notification_routing_key)
        dead = broker.receive(settings.notification_queue)
        assert dead is not None
        broker.reject(dead, requeue=False)
        dead_letter = _receive_eventually(broker, settings.dead_letter_queue)
        assert (
            dead_letter is not None
        ), "dead-lettered message did not reach the DLQ within 5 seconds"
        assert dead_letter.message_id == envelope.id
        assert MessageEnvelope.from_json(dead_letter.body) == envelope
        broker.ack(dead_letter)
    finally:
        broker.close()
        parameters = pika.URLParameters(broker_url)
        connection = pika.BlockingConnection(parameters)
        try:
            channel = connection.channel()
            for queue in (settings.notification_queue, settings.dead_letter_queue):
                channel.queue_delete(queue=queue)
            for exchange in (settings.exchange, settings.dead_letter_exchange):
                channel.exchange_delete(exchange=exchange)
        finally:
            connection.close()
