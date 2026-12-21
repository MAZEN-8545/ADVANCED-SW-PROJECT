"""Deterministic in-memory transport double for broker unit tests."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable, Mapping
from uuid import uuid4

from app.broker.messages import MessageEnvelope
from app.broker.protocol import BrokerDelivery


class InMemoryBroker:
    """Implements ``MessageBroker`` with queues, explicit ack and a DLQ."""

    def __init__(
        self,
        *,
        queue: str = "paylink.notifications",
        dead_letter_queue: str = "paylink.notifications.dlq",
        routing_key: str = "payment.notification.requested",
    ) -> None:
        self.queue = queue
        self.dead_letter_queue = dead_letter_queue
        self.routing_key = routing_key
        self.queues: dict[str, deque[BrokerDelivery]] = defaultdict(deque)
        self.in_flight: dict[object, tuple[str, BrokerDelivery]] = {}
        self.published: list[tuple[MessageEnvelope, str, dict[str, str]]] = []
        self.acked: list[BrokerDelivery] = []
        self.rejected: list[tuple[BrokerDelivery, bool]] = []
        self.dead_letters: list[BrokerDelivery] = []
        self.publish_hook: Callable[[MessageEnvelope, str, dict[str, str]], None] | None = None
        self.closed = False
        self.ensure_calls = 0

    def ensure_topology(self) -> None:
        self.ensure_calls += 1

    def publish(
        self,
        envelope: MessageEnvelope,
        routing_key: str,
        *,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        copied = dict(headers or {})
        if self.publish_hook is not None:
            self.publish_hook(envelope, routing_key, copied)
        delivery = BrokerDelivery(
            message_id=envelope.id,
            event_type=envelope.type,
            body=envelope.to_json().encode("utf-8"),
            headers=copied,
            routing_key=routing_key,
            token=uuid4(),
        )
        self.queues[self.queue].append(delivery)
        self.published.append((envelope, routing_key, copied))

    def enqueue_raw(
        self,
        body: bytes,
        *,
        message_id: object | None = None,
        event_type: str = "",
        headers: Mapping[str, str] | None = None,
        routing_key: str | None = None,
    ) -> BrokerDelivery:
        delivery = BrokerDelivery(
            message_id=message_id,  # type: ignore[arg-type]
            event_type=event_type,
            body=body,
            headers=dict(headers or {}),
            routing_key=routing_key or self.routing_key,
            token=uuid4(),
        )
        self.queues[self.queue].append(delivery)
        return delivery

    def receive(self, queue: str) -> BrokerDelivery | None:
        pending = self.queues.get(queue)
        if not pending:
            return None
        delivery = pending.popleft()
        self.in_flight[delivery.token] = (queue, delivery)
        return delivery

    def ack(self, delivery: BrokerDelivery) -> None:
        self.in_flight.pop(delivery.token, None)
        self.acked.append(delivery)

    def reject(self, delivery: BrokerDelivery, *, requeue: bool) -> None:
        origin, stored = self.in_flight.pop(delivery.token, (self.queue, delivery))
        self.rejected.append((delivery, requeue))
        if requeue:
            redelivery = BrokerDelivery(
                message_id=stored.message_id,
                event_type=stored.event_type,
                body=stored.body,
                redelivered=True,
                headers=stored.headers,
                routing_key=stored.routing_key,
                token=uuid4(),
            )
            self.queues[origin].append(redelivery)
        else:
            self.dead_letters.append(stored)
            self.queues[self.dead_letter_queue].append(stored)

    def close(self) -> None:
        self.closed = True
