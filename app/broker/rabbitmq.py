"""RabbitMQ transport with publisher confirms, persistent messages and a DLQ."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from uuid import UUID

import pika
from pika import BasicProperties, BlockingConnection, URLParameters

from .config import BrokerSettings
from .messages import MessageEnvelope
from .protocol import BrokerDelivery

log = logging.getLogger(__name__)


class RabbitMQBroker:
    """Synchronous RabbitMQ adapter; one instance is owned by one worker."""

    def __init__(self, settings: BrokerSettings) -> None:
        self._settings = settings
        self._connection: BlockingConnection | None = None
        self._channel = None

    def _ensure_channel(self):
        if (
            self._channel is not None
            and self._connection is not None
            and self._connection.is_open
            and self._channel.is_open
        ):
            return self._channel
        self._drop_channel()
        parameters = URLParameters(self._settings.url)
        parameters.socket_timeout = self._settings.connect_timeout_seconds
        parameters.blocked_connection_timeout = self._settings.connect_timeout_seconds
        parameters.connection_attempts = 1
        connection = BlockingConnection(parameters)
        channel = connection.channel()
        channel.basic_qos(prefetch_count=self._settings.prefetch_count)
        self._declare_topology(channel)
        channel.confirm_delivery()
        self._connection = connection
        self._channel = channel
        return channel

    def _declare_topology(self, channel) -> None:
        settings = self._settings
        channel.exchange_declare(
            exchange=settings.dead_letter_exchange,
            exchange_type="direct",
            durable=True,
        )
        channel.queue_declare(queue=settings.dead_letter_queue, durable=True)
        channel.queue_bind(
            queue=settings.dead_letter_queue,
            exchange=settings.dead_letter_exchange,
            routing_key=settings.dead_letter_routing_key,
        )
        channel.exchange_declare(
            exchange=settings.exchange,
            exchange_type="topic",
            durable=True,
        )
        channel.queue_declare(
            queue=settings.notification_queue,
            durable=True,
            arguments={
                "x-dead-letter-exchange": settings.dead_letter_exchange,
                "x-dead-letter-routing-key": settings.dead_letter_routing_key,
            },
        )
        channel.queue_bind(
            queue=settings.notification_queue,
            exchange=settings.exchange,
            routing_key=settings.notification_routing_key,
        )

    def _drop_channel(self) -> None:
        connection = self._connection
        self._channel = None
        self._connection = None
        if connection is not None and connection.is_open:
            try:
                connection.close()
            except Exception:
                log.debug("RabbitMQ close during reconnect failed", exc_info=True)

    def ensure_topology(self) -> None:
        self._ensure_channel()

    def publish(
        self,
        envelope: MessageEnvelope,
        routing_key: str,
        *,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        channel = self._ensure_channel()
        all_headers = {"schema_version": str(envelope.version)}
        if headers:
            all_headers.update({str(key): str(value) for key, value in headers.items()})
        properties = BasicProperties(
            content_type="application/json",
            content_encoding="utf-8",
            delivery_mode=pika.DeliveryMode.Persistent,
            message_id=str(envelope.id),
            type=envelope.type,
            timestamp=int(envelope.occurred_at.timestamp()),
            headers=all_headers,
        )
        try:
            channel.basic_publish(
                exchange=self._settings.exchange,
                routing_key=routing_key,
                body=envelope.to_json().encode("utf-8"),
                properties=properties,
                mandatory=True,
            )
        except Exception:
            self._drop_channel()
            raise

    def receive(self, queue: str) -> BrokerDelivery | None:
        channel = self._ensure_channel()
        try:
            method, properties, body = channel.basic_get(queue=queue, auto_ack=False)
        except Exception:
            self._drop_channel()
            raise
        if method is None:
            return None
        raw_id = getattr(properties, "message_id", None)
        try:
            message_id = UUID(raw_id) if raw_id else None
        except (TypeError, ValueError):
            message_id = None
        raw_headers = getattr(properties, "headers", None) or {}
        headers = {
            str(key): value.decode("utf-8") if isinstance(value, bytes) else str(value)
            for key, value in raw_headers.items()
        }
        return BrokerDelivery(
            message_id=message_id,
            event_type=getattr(properties, "type", "") or "",
            body=bytes(body),
            redelivered=bool(getattr(method, "redelivered", False)),
            token=method.delivery_tag,
            headers=headers,
            routing_key=getattr(method, "routing_key", "") or "",
        )

    def ack(self, delivery: BrokerDelivery) -> None:
        channel = self._ensure_channel()
        try:
            channel.basic_ack(delivery_tag=delivery.token)
        except Exception:
            self._drop_channel()
            raise

    def reject(self, delivery: BrokerDelivery, *, requeue: bool) -> None:
        channel = self._ensure_channel()
        try:
            channel.basic_nack(
                delivery_tag=delivery.token,
                multiple=False,
                requeue=requeue,
            )
        except Exception:
            self._drop_channel()
            raise

    def close(self) -> None:
        self._drop_channel()
