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

from .models import Notification, NotificationStatus
from .observers import NotificationObserver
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
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._renderer = renderer
        self._observers = list(observers)
        if not self._observers:
            raise ValueError("NotificationService requires at least one observer")
        self._clock = clock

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

    def _dialect(self, session: Session) -> str:
        dialect = session.get_bind().dialect.name
        if dialect not in SUPPORTED_DIALECTS:
            raise NotImplementedError(f"unsupported database dialect for notifications: {dialect}")
        return dialect

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("NotificationService clock must return a timezone-aware datetime")
        return now.astimezone(UTC)

    def _already_enqueued(self, session: Session, notice_id: UUID) -> bool:
        return (
            session.scalar(
                select(Notification.id).where(Notification.notice_id == notice_id).limit(1)
            )
            is not None
        )
