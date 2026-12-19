"""Broker transport protocol and delivery value object."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from .messages import MessageEnvelope


@dataclass(frozen=True)
class BrokerDelivery:
    """One received message that must be acknowledged or rejected explicitly."""

    message_id: UUID | None
    event_type: str
    body: bytes
    redelivered: bool = False
    token: object | None = None
    headers: Mapping[str, str] = field(default_factory=dict)
    routing_key: str = ""


class MessageBroker(Protocol):
    """Minimal at-least-once transport used by the relay and consumer workers."""

    def ensure_topology(self) -> None: ...

    def publish(
        self,
        envelope: MessageEnvelope,
        routing_key: str,
        *,
        headers: Mapping[str, str] | None = None,
    ) -> None: ...

    def receive(self, queue: str) -> BrokerDelivery | None: ...

    def ack(self, delivery: BrokerDelivery) -> None: ...

    def reject(self, delivery: BrokerDelivery, *, requeue: bool) -> None: ...

    def close(self) -> None: ...
