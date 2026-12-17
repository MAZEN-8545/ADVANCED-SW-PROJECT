"""Notification service: persist delivery work inside the caller's transaction."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.payment_processing.contracts import PaymentNotice

from .config import NotificationRules
from .directory import RecipientDirectory
from .models import Notification, NotificationStatus
from .observers import (
    DeliveryRequest,
    NotificationChannel,
    NotificationObserver,
    Recipient,
)
from .templates import TemplateContext, TemplateRenderer

SUPPORTED_DIALECTS = frozenset({"postgresql", "sqlite"})


def utc_now() -> datetime:
    return datetime.now(UTC)


class NotificationService:
    """Persist one notification row per configured channel for a payment notice."""

    def __init__(
        self,
        renderer: TemplateRenderer,
        observers: Iterable[NotificationObserver],
        recipient_directory: RecipientDirectory,
        clock: Callable[[], datetime] = utc_now,
        rules: NotificationRules | None = None,
    ) -> None:
        self._renderer = renderer
        self._observers = list(observers)
        if not self._observers:
            raise ValueError("NotificationService requires at least one observer")
        self._observers_by_channel = {observer.channel: observer for observer in self._observers}
        self._recipient_directory = recipient_directory
        self._clock = clock
        self._rules = rules if rules is not None else NotificationRules.load()

    def enqueue(self, session: Session, notice: PaymentNotice) -> None:
        dialect = self._dialect(session)
        if self._already_enqueued(session, notice.id):
            return

        now = self._now()
        context = TemplateContext(
            reference=str(notice.reference),
            reason=notice.reason if notice.kind == "payment.failed" else None,
        )
        content = self._renderer.render(notice.kind, context)
        rows = [
            {
                "id": uuid4(),
                "notice_id": notice.id,
                "reference": notice.reference,
                "recipient_account_id": notice.recipient,
                "channel": observer.channel,
                "template_code": notice.kind,
                "content": content,
                "status": NotificationStatus.PENDING,
                "attempt_count": 0,
                "last_attempt_at": None,
                "next_retry_at": now,
                "last_error": None,
                "created_at": now,
            }
            for observer in self._observers
        ]

        insert_fn = postgresql_insert if dialect == "postgresql" else sqlite_insert
        statement = (
            insert_fn(Notification)
            .values(rows)
            .on_conflict_do_nothing(index_elements=[Notification.notice_id, Notification.channel])
        )
        session.execute(statement)

    def history(self, session: Session, reference: UUID) -> list[dict]:
        """Return one aggregated delivery-history entry per notice for a payment."""
        rows = session.scalars(
            select(Notification)
            .where(Notification.reference == reference)
            .order_by(Notification.notice_id, Notification.channel)
        ).all()
        entries: dict[UUID, dict] = {}
        for row in rows:
            entry = entries.setdefault(
                row.notice_id,
                {
                    "id": str(row.notice_id),
                    "kind": row.template_code,
                    "channels": [],
                },
            )
            entry["channels"].append(
                {
                    "channel": row.channel.value,
                    "status": row.status.value,
                    "attempts": row.attempt_count,
                    "last_attempt_at": (
                        row.last_attempt_at.isoformat() if row.last_attempt_at is not None else None
                    ),
                    "last_error": row.last_error,
                }
            )
        return list(entries.values())

    def dispatch_due(
        self,
        session: Session,
        now: datetime | None = None,
        limit: int = 20,
    ) -> None:
        """Attempt delivery for due PENDING notifications in bounded batches.

        Missing recipients and provider failures are expected outcomes represented
        by ``None`` lookups and failed ``DeliveryResult`` values. Unexpected lookup,
        observer, or database errors propagate to the caller.
        """
        dispatch_time = self._resolve_now(now)
        if limit <= 0:
            raise ValueError("dispatch_due limit must be positive")
        rows = session.scalars(
            select(Notification)
            .where(
                Notification.status == NotificationStatus.PENDING,
                Notification.next_retry_at <= dispatch_time,
            )
            .order_by(Notification.next_retry_at, Notification.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()
        dispatch_plan = [
            (notification, self._observer_for(notification.channel)) for notification in rows
        ]

        for notification, observer in dispatch_plan:
            recipient = self._recipient_directory.lookup(session, notification.recipient_account_id)
            if recipient is None:
                recipient = Recipient(account_id=notification.recipient_account_id)
            result = observer.deliver(
                DeliveryRequest(content=notification.content, recipient=recipient)
            )
            notification.attempt_count += 1
            notification.last_attempt_at = dispatch_time
            if result.delivered:
                notification.status = NotificationStatus.SENT
                notification.last_error = None
                notification.next_retry_at = None
            else:
                notification.last_error = result.error
                if notification.attempt_count > self._rules.max_retries:
                    notification.status = NotificationStatus.UNDELIVERED
                    notification.next_retry_at = None
                else:
                    delay = self._rules.retry_delays[notification.attempt_count - 1]
                    notification.status = NotificationStatus.PENDING
                    notification.next_retry_at = dispatch_time + delay

        session.flush()

    def _observer_for(self, channel: NotificationChannel) -> NotificationObserver:
        observer = self._observers_by_channel.get(channel)
        if observer is None:
            raise ValueError(f"no observer configured for notification channel: {channel.value}")
        return observer

    def _dialect(self, session: Session) -> str:
        dialect = session.get_bind().dialect.name
        if dialect not in SUPPORTED_DIALECTS:
            raise NotImplementedError(f"unsupported database dialect for notifications: {dialect}")
        return dialect

    def _now(self) -> datetime:
        return self._normalize_timezone_aware(
            self._clock(), "NotificationService clock must return a timezone-aware datetime"
        )

    def _resolve_now(self, now: datetime | None) -> datetime:
        if now is None:
            return self._now()
        return self._normalize_timezone_aware(
            now, "dispatch_due now must be a timezone-aware datetime"
        )

    @staticmethod
    def _normalize_timezone_aware(value: datetime, message: str) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(message)
        return value.astimezone(UTC)

    def _already_enqueued(self, session: Session, notice_id: UUID) -> bool:
        return (
            session.scalar(
                select(Notification.id).where(Notification.notice_id == notice_id).limit(1)
            )
            is not None
        )
