"""Message broker infrastructure and the Payment-to-Notifications bridge.

RabbitMQ is an infrastructure dependency behind :class:`MessageBroker`; the
transactional outbox remains the source of truth for payment notices.
"""

from .composition import BrokerRuntime, build_broker_runtime
from .config import BrokerSettings
from .messages import (
    EVENT_VERSION,
    PAYMENT_NOTIFICATION_REQUESTED,
    MessageEnvelope,
    NotificationRequestedPayload,
)
from .notifications import (
    RETRY_HEADER,
    ClaimedNotice,
    ConsumerResult,
    NotificationBrokerConsumerWorker,
    NotificationOutboxRelay,
    RelayResult,
)
from .protocol import BrokerDelivery, MessageBroker
from .rabbitmq import RabbitMQBroker

__all__ = [
    "EVENT_VERSION",
    "PAYMENT_NOTIFICATION_REQUESTED",
    "RETRY_HEADER",
    "BrokerDelivery",
    "BrokerRuntime",
    "BrokerSettings",
    "ClaimedNotice",
    "ConsumerResult",
    "MessageBroker",
    "MessageEnvelope",
    "NotificationBrokerConsumerWorker",
    "NotificationOutboxRelay",
    "NotificationRequestedPayload",
    "RabbitMQBroker",
    "RelayResult",
    "build_broker_runtime",
]
