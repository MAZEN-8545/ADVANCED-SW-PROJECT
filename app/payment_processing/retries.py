"""Durable work discovery and the command that re-queries an Unknown payment."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, or_, select
from starlette.concurrency import run_in_threadpool

from app.biller_integration.base import BillerResult
from app.shared.audit import record_audit

from .contracts import PaymentNotice
from .models import NotificationOutbox, Payment
from .service import PaymentService
from .state import PaymentStatus as S

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RequeryPayment:
    """An invokable request to look up one payment by its stable reference."""

    reference: UUID

    async def execute(self, receiver: PaymentWorker) -> None:
        claim = await run_in_threadpool(receiver.claim_query, self.reference)
        if claim is None:
            return
        token, biller_code = claim
        service = receiver.service
        result = await service.call_biller(
            self.reference,
            service.ports.billers.query_status(biller_code, str(self.reference)),
        )
        await run_in_threadpool(receiver.finish_query, self.reference, token, result)


# Think of it as a worker that repeatedly checks the database:
# Are there any notification requests waiting to be delivered?

""" so the idea of storing the details of the information in the database then send it
to the notification throw a worker to make sure the notification reach the customer
 if the app craches"""


class PaymentWorker:
    def __init__(self, service: PaymentService, *, handoff_notifications: bool = True):
        self.service = service
        self.handoff_notifications = handoff_notifications

    def claim_query(self, reference: UUID) -> tuple[UUID, str] | None:
        service = self.service
        with service.sessions.begin() as session:
            payment = service.get_payment(session, reference, lock=True)
            now = service.clock()
            if (
                payment.status != S.UNKNOWN
                or payment.next_query_at is None
                or payment.next_query_at > now
                or (payment.query_lease_until and payment.query_lease_until > now)
            ):
                return None
            payment.query_token = uuid4()
            payment.query_lease_until = now + timedelta(
                seconds=service.rules.billers.live_timeout_seconds
                + service.rules.payment_worker_poll_seconds,
            )
            service.add_event(
                session,
                payment,
                "BILLER_CALL",
                "requery",
                operation="query_status",
                attempt=payment.query_attempts + 1,
            )
            return payment.query_token, payment.biller_code

    def finish_query(self, reference: UUID, token: UUID, result: BillerResult) -> None:
        service = self.service
        with service.sessions.begin() as session:
            payment = service.get_payment(session, reference, lock=True)
            if payment.status != S.UNKNOWN or payment.query_token != token:
                service.add_event(
                    session, payment, "BILLER_RESULT_IGNORED", "requery", status=result.status
                )
                return
            payment.query_attempts += 1
            minutes = payment.retry_minutes
            payment.next_query_at = (
                payment.unknown_at + timedelta(minutes=minutes[payment.query_attempts])
                if payment.query_attempts < len(minutes)
                else None
            )
            payment.query_token = None
            payment.query_lease_until = None
            service.apply_result(session, payment, payment.biller_code, result, "requery")

    def _due(self) -> list[tuple[UUID, S]]:
        service = self.service
        now = service.clock()
        with service.sessions() as session:
            return session.execute(
                select(Payment.reference, Payment.status)
                .where(
                    or_(
                        Payment.status == S.FUNDS_HELD,
                        and_(Payment.status == S.SENT_TO_BILLER, Payment.biller_deadline <= now),
                        and_(
                            Payment.status == S.UNKNOWN,
                            Payment.next_query_at <= now,
                            or_(
                                Payment.query_lease_until.is_(None),
                                Payment.query_lease_until <= now,
                            ),
                        ),
                    )
                )
                .order_by(Payment.updated_at, Payment.reference)
                .limit(
                    service.rules.payment_worker_batch_size,
                )
            ).all()

    def _expire_dispatch(self, reference: UUID) -> None:
        service = self.service
        with service.sessions.begin() as session:
            payment = service.get_payment(session, reference, lock=True)
            if payment.status == S.SENT_TO_BILLER and payment.biller_deadline <= service.clock():
                service.mark_unknown(session, payment, "worker", "biller confirmation timed out")

    async def _process(self, reference: UUID, status: S) -> None:
        try:
            if status == S.FUNDS_HELD:
                await self.service.send(reference)
            elif status == S.SENT_TO_BILLER:
                await run_in_threadpool(self._expire_dispatch, reference)
            else:
                await RequeryPayment(reference).execute(self)
        except Exception:
            log.exception("Payment worker could not advance %s", reference)

    def deliver_notifications(self) -> None:
        service = self.service
        now = service.clock()
        with service.sessions.begin() as session:
            notices = session.scalars(
                select(NotificationOutbox)
                .where(
                    NotificationOutbox.due_at <= now,
                )
                .order_by(NotificationOutbox.due_at)
                .limit(
                    service.rules.payment_worker_batch_size,
                )
                .with_for_update(skip_locked=True)
            ).all()
            for notice in notices:
                payment = service.get_payment(session, notice.reference)
                try:
                    with session.begin_nested():
                        service.ports.notifications.enqueue(
                            session,
                            PaymentNotice(
                                notice.id,
                                notice.reference,
                                payment.payer_id,
                                notice.kind,
                                notice.reason,
                            ),
                        )
                        record_audit(
                            session,
                            actor_id=None,
                            actor_role="system",
                            action="NOTIFICATION_HANDED_OFF",
                            object_type="payment",
                            object_id=notice.reference,
                            details={"notification_id": str(notice.id), "kind": notice.kind},
                            occurred_at=now,
                        )
                        session.delete(notice)
                except Exception:
                    log.exception("Payment notice %s could not be enqueued", notice.id)
                    notice.due_at = now + timedelta(
                        seconds=service.rules.payment_notification_retry_seconds,
                    )
                    record_audit(
                        session,
                        actor_id=None,
                        actor_role="system",
                        action="NOTIFICATION_HANDOFF_FAILED",
                        reason="notification handoff failed",
                        object_type="payment",
                        object_id=notice.reference,
                        details={
                            "notification_id": str(notice.id),
                            "kind": notice.kind,
                            "retry_at": notice.due_at.isoformat(),
                        },
                        occurred_at=now,
                    )

    async def run_once(self) -> None:
        due = await run_in_threadpool(self._due)
        await asyncio.gather(*(self._process(reference, status) for reference, status in due))
        if self.handoff_notifications:
            await run_in_threadpool(self.deliver_notifications)

    async def run(self) -> None:
        while True:
            try:
                await self.run_once()
            except Exception:
                log.exception("Payment worker cycle failed")
            await asyncio.sleep(self.service.rules.payment_worker_poll_seconds)
