"""Payment-to-Notifications bridge over the durable outbox and RabbitMQ.

The outbox row remains the source of truth until the consumer persists the
Notifications work. The relay claims due rows with a lease, publishes a
versioned event with the stable outbox id, waits for a publisher confirm and
marks the row published. The consumer commits idempotency state, notification
rows, audit and removal of the outbox row in one transaction before acking the
broker message. Repeated delivery therefore never duplicates notifications.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.payment_processing.contracts import NotificationPort, PaymentNotice
from app.payment_processing.models import NotificationOutbox, Payment
from app.shared.audit import record_audit

from .config import BrokerSettings
from .messages import (
    PAYMENT_NOTIFICATION_REQUESTED,
    MessageEnvelope,
    NotificationRequestedPayload,
)
from .models import BrokerProcessedMessage
from .protocol import BrokerDelivery, MessageBroker

log = logging.getLogger(__name__)
RETRY_HEADER = "x-retry-count"


def utc_now() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _retry_count(delivery: BrokerDelivery) -> int:
    raw = str(delivery.headers.get(RETRY_HEADER, "0")).strip()
    try:
        return max(int(raw), 0)
    except ValueError:
        return 0


class _DuplicateEnvelope(Exception):
    """A concurrent consumer committed the same message id first."""


@dataclass(frozen=True)
class ClaimedNotice:
    """Data copied out of a claimed outbox row for publishing outside the lock."""

    notice_id: UUID
    reference: UUID
    recipient: UUID
    kind: str
    reason: str | None
    occurred_at: datetime
    token: UUID
    attempt: int


@dataclass(frozen=True)
class RelayResult:
    claimed: int = 0
    published: int = 0
    failed: int = 0


@dataclass(frozen=True)
class ConsumerResult:
    received: int = 0
    processed: int = 0
    duplicates: int = 0
    retried: int = 0
    dead_lettered: int = 0


class NotificationOutboxRelay:
    """Publish due ``NotificationOutbox`` rows to the broker with confirms."""

    def __init__(
        self,
        sessions: sessionmaker[Session],
        broker: MessageBroker,
        settings: BrokerSettings,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._broker = broker
        self._settings = settings
        self._clock = clock

    def _claim_due(self, now: datetime) -> list[ClaimedNotice]:
        with self._sessions.begin() as session:
            rows = session.scalars(
                select(NotificationOutbox)
                .where(
                    NotificationOutbox.due_at <= now,
                    NotificationOutbox.published_at.is_(None),
                    or_(
                        NotificationOutbox.publish_lease_until.is_(None),
                        NotificationOutbox.publish_lease_until <= now,
                    ),
                )
                .order_by(NotificationOutbox.due_at, NotificationOutbox.id)
                .limit(self._settings.batch_size)
                .with_for_update(skip_locked=True)
            ).all()
            claimed: list[ClaimedNotice] = []
            for notice in rows:
                payment = session.get(Payment, notice.reference)
                if payment is None:
                    log.error("Notification outbox row %s has no payment", notice.id)
                    continue
                token = uuid4()
                attempts = (notice.publish_attempts or 0) + 1
                notice.publish_token = token
                notice.publish_lease_until = now + timedelta(
                    seconds=self._settings.claim_lease_seconds
                )
                notice.publish_attempts = attempts
                claimed.append(
                    ClaimedNotice(
                        notice_id=notice.id,
                        reference=notice.reference,
                        recipient=payment.payer_id,
                        kind=notice.kind,
                        reason=notice.reason,
                        occurred_at=_as_utc(notice.due_at),
                        token=token,
                        attempt=attempts,
                    )
                )
            return claimed

    def _mark_published(self, item: ClaimedNotice, now: datetime) -> bool:
        with self._sessions.begin() as session:
            notice = session.get(NotificationOutbox, item.notice_id, with_for_update=True)
            if notice is None:
                # A very fast consumer may already have processed and removed it.
                return True
            if notice.publish_token != item.token:
                return False
            notice.published_at = now
            notice.publish_token = None
            notice.publish_lease_until = None
            notice.last_publish_error = None
            record_audit(
                session,
                actor_id=None,
                actor_role="system",
                action="NOTIFICATION_PUBLISHED",
                object_type="payment",
                object_id=item.reference,
                details={
                    "notification_id": str(item.notice_id),
                    "kind": item.kind,
                    "transport": "broker",
                    "attempt": item.attempt,
                },
                occurred_at=now,
            )
            return True

    def _mark_failed(self, item: ClaimedNotice, now: datetime, error: Exception) -> None:
        message = f"{type(error).__name__}: {error}"[:500]
        with self._sessions.begin() as session:
            notice = session.get(NotificationOutbox, item.notice_id, with_for_update=True)
            if notice is None or notice.publish_token != item.token:
                return
            retry_at = now + timedelta(seconds=self._settings.publish_retry_seconds)
            notice.publish_token = None
            notice.publish_lease_until = None
            notice.due_at = retry_at
            notice.last_publish_error = message
            record_audit(
                session,
                actor_id=None,
                actor_role="system",
                action="NOTIFICATION_HANDOFF_FAILED",
                reason="notification handoff failed",
                object_type="payment",
                object_id=item.reference,
                details={
                    "notification_id": str(item.notice_id),
                    "kind": item.kind,
                    "transport": "broker",
                    "attempt": item.attempt,
                    "retry_at": retry_at.isoformat(),
                    "error": message,
                },
                occurred_at=now,
            )

    def run_once(self) -> RelayResult:
        self._broker.ensure_topology()
        now = _as_utc(self._clock())
        claimed = self._claim_due(now)
        published = 0
        failed = 0
        for item in claimed:
            envelope = MessageEnvelope(
                id=item.notice_id,
                type=PAYMENT_NOTIFICATION_REQUESTED,
                occurred_at=item.occurred_at,
                payload=NotificationRequestedPayload(
                    reference=item.reference,
                    recipient=item.recipient,
                    kind=item.kind,
                    reason=item.reason,
                ),
            )
            try:
                self._broker.publish(envelope, self._settings.notification_routing_key)
            except Exception as error:
                failed += 1
                log.exception("Could not publish notification %s", item.notice_id)
                try:
                    self._mark_failed(item, now, error)
                except Exception:
                    log.exception("Could not record publish failure for %s", item.notice_id)
                continue
            try:
                self._mark_published(item, now)
            except Exception:
                failed += 1
                log.exception("Could not mark notification %s published", item.notice_id)
                continue
            published += 1
        return RelayResult(claimed=len(claimed), published=published, failed=failed)

    async def run(self) -> None:
        while True:
            try:
                await run_in_threadpool(self.run_once)
            except Exception:
                log.exception("Notification outbox relay cycle failed")
            await asyncio.sleep(self._settings.worker_poll_seconds)

    def close(self) -> None:
        self._broker.close()


class NotificationBrokerConsumerWorker:
    """Idempotent consumer that turns broker events into Notification rows."""

    def __init__(
        self,
        sessions: sessionmaker[Session],
        notifications: NotificationPort,
        broker: MessageBroker,
        settings: BrokerSettings,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._sessions = sessions
        self._notifications = notifications
        self._broker = broker
        self._settings = settings
        self._clock = clock

    def _deliver(self, envelope: MessageEnvelope) -> str:
        now = _as_utc(self._clock())
        payload = envelope.payload
        with self._sessions.begin() as session:
            if session.get(BrokerProcessedMessage, envelope.id) is not None:
                return "duplicate"
            session.add(
                BrokerProcessedMessage(
                    message_id=envelope.id,
                    event_type=envelope.type,
                    processed_at=now,
                )
            )
            try:
                session.flush()
            except IntegrityError as error:
                raise _DuplicateEnvelope from error
            self._notifications.enqueue(
                session,
                PaymentNotice(
                    id=envelope.id,
                    reference=payload.reference,
                    recipient=payload.recipient,
                    kind=payload.kind,
                    reason=payload.reason,
                ),
            )
            outbox = session.get(NotificationOutbox, envelope.id)
            if outbox is not None:
                session.delete(outbox)
            record_audit(
                session,
                actor_id=None,
                actor_role="system",
                action="NOTIFICATION_HANDED_OFF",
                object_type="payment",
                object_id=payload.reference,
                details={
                    "notification_id": str(envelope.id),
                    "kind": payload.kind,
                    "transport": "broker",
                },
                occurred_at=now,
            )
            return "processed"

    def _retry_or_dead_letter(
        self,
        delivery: BrokerDelivery,
        envelope: MessageEnvelope,
        error: Exception,
    ) -> str:
        attempts = _retry_count(delivery)
        if attempts >= self._settings.consumer_max_retries:
            log.error(
                "Notification event %s failed after %s retries; dead-lettering: %s",
                envelope.id,
                attempts,
                error,
            )
            self._broker.reject(delivery, requeue=False)
            return "dead_lettered"
        headers = dict(delivery.headers)
        headers[RETRY_HEADER] = str(attempts + 1)
        routing_key = delivery.routing_key or self._settings.notification_routing_key
        try:
            self._broker.publish(envelope, routing_key, headers=headers)
        except Exception:
            log.exception(
                "Could not republish notification %s for retry; requeueing original",
                envelope.id,
            )
            self._broker.reject(delivery, requeue=True)
            return "retried"
        self._broker.ack(delivery)
        return "retried"

    def process_delivery(self, delivery: BrokerDelivery) -> str:
        try:
            envelope = MessageEnvelope.from_json(delivery.body)
        except Exception as error:
            log.warning(
                "Malformed broker message dead-lettered: %s",
                type(error).__name__,
            )
            self._broker.reject(delivery, requeue=False)
            return "dead_lettered"
        if delivery.message_id is not None and delivery.message_id != envelope.id:
            log.warning("Broker message id disagrees with envelope %s; dead-lettering", envelope.id)
            self._broker.reject(delivery, requeue=False)
            return "dead_lettered"
        if delivery.event_type and delivery.event_type != envelope.type:
            log.warning("Broker event type disagrees with envelope %s; dead-lettering", envelope.id)
            self._broker.reject(delivery, requeue=False)
            return "dead_lettered"
        try:
            outcome = self._deliver(envelope)
        except _DuplicateEnvelope:
            outcome = "duplicate"
        except Exception as error:
            log.exception("Notification event %s processing failed", envelope.id)
            return self._retry_or_dead_letter(delivery, envelope, error)
        self._broker.ack(delivery)
        return outcome

    def run_once(self, limit: int | None = None) -> ConsumerResult:
        if limit is not None and limit <= 0:
            raise ValueError("consumer batch limit must be positive")
        batch_size = limit if limit is not None else self._settings.batch_size
        counts = {
            "processed": 0,
            "duplicates": 0,
            "retried": 0,
            "dead_lettered": 0,
        }
        received = 0
        for _ in range(batch_size):
            delivery = self._broker.receive(self._settings.notification_queue)
            if delivery is None:
                break
            received += 1
            outcome = self.process_delivery(delivery)
            key = "duplicates" if outcome == "duplicate" else outcome
            counts[key] += 1
        return ConsumerResult(received=received, **counts)

    async def run(self) -> None:
        while True:
            try:
                await run_in_threadpool(self.run_once)
            except Exception:
                log.exception("Notification broker consumer cycle failed")
            await asyncio.sleep(self._settings.worker_poll_seconds)

    def close(self) -> None:
        self._broker.close()
