"""Payment history, support reads, daily totals and the separate FR-27 refund workflow."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.shared.audit import AuditEntry, record_audit

from .contracts import PaymentError, PaymentFee, Principal
from .models import NotificationOutbox, Payment, PaymentEvent, RefundRequest
from .service import PaymentService
from .state import PaymentStatus


def _owned_payment(
    service: PaymentService,
    session: Session,
    payer: Principal,
    reference: UUID,
    *,
    lock=False,
) -> Payment:
    payment = service.get_payment(session, reference, lock=lock)
    if payment.payer_id != payer.account_id:
        raise PaymentError(404, "payment not found")
    return payment


def payment_history(service: PaymentService, payer: Principal, limit: int, offset: int):
    with service.sessions() as session:
        return session.scalars(
            select(Payment)
            .where(
                Payment.payer_id == payer.account_id,
            )
            .order_by(Payment.created_at.desc(), Payment.reference.desc())
            .limit(limit)
            .offset(offset)
        ).all()


def _events(session: Session, reference: UUID):
    return select(PaymentEvent).where(PaymentEvent.reference == reference).order_by(PaymentEvent.id)


def payment_details(service: PaymentService, payer: Principal, reference: UUID) -> Payment:
    with service.sessions() as session:
        return _owned_payment(service, session, payer, reference)


def payment_events(
    service: PaymentService, payer: Principal, reference: UUID, limit: int, offset: int
):
    with service.sessions() as session:
        _owned_payment(service, session, payer, reference)
        return session.scalars(_events(session, reference).limit(limit).offset(offset)).all()


def support_details(service: PaymentService, reference: UUID) -> dict:
    with service.sessions() as session:
        # Producers lock this row for all changes to state, events and refund records.
        payment = session.get(Payment, reference, with_for_update={"read": True})
        if payment is None:
            raise PaymentError(404, "payment not found")
        pending_notices = session.scalars(
            select(NotificationOutbox).where(
                NotificationOutbox.reference == reference,
            )
        ).all()
        notifications = service.ports.notifications.history(session, reference)
        delivered_ids = {str(notice.get("id")) for notice in notifications}
        audit = session.scalars(
            select(AuditEntry)
            .where(
                AuditEntry.object_type == "payment",
                AuditEntry.object_id == str(reference),
            )
            .order_by(AuditEntry.id)
        ).all()
        return {
            "payment": payment,
            "payer_id": payment.payer_id,
            "events": session.scalars(_events(session, reference)).all(),
            "ledger_entries": service.ports.wallet.history(session, reference),
            "notifications": [
                *notifications,
                *(
                    {"id": str(notice.id), "kind": notice.kind, "status": "awaiting_handoff"}
                    for notice in pending_notices
                    if str(notice.id) not in delivered_ids
                ),
            ],
            "refund": session.get(RefundRequest, reference),
            "audit": audit,
        }


def payment_audit(service: PaymentService, reference: UUID) -> list[AuditEntry]:
    with service.sessions() as session:
        if session.get(Payment, reference) is None:
            raise PaymentError(404, "payment not found")
        return session.scalars(
            select(AuditEntry)
            .where(
                AuditEntry.object_type == "payment",
                AuditEntry.object_id == str(reference),
            )
            .order_by(AuditEntry.id)
        ).all()


def request_refund(
    service: PaymentService,
    payer: Principal,
    reference: UUID,
    reason: str,
) -> RefundRequest:
    with service.sessions.begin() as session:
        payment = _owned_payment(service, session, payer, reference, lock=True)
        if payment.status != PaymentStatus.COMPLETED:
            raise PaymentError(409, "only completed payments can be refunded on request")
        refund = session.get(RefundRequest, reference)
        if refund is not None:
            if refund.reason != reason:
                raise PaymentError(409, "a refund request already exists")
            return refund
        refund = RefundRequest(reference=reference, reason=reason, requested_at=service.clock())
        session.add(refund)
        service.add_event(
            session,
            payment,
            "REFUND_REQUESTED",
            "payment",
            reason,
            actor_id=str(payer.account_id),
            actor_role=payer.role,
        )
        record_audit(
            session,
            actor_id=payer.account_id,
            actor_role=payer.role,
            action="REFUND_REQUESTED",
            reason=reason,
            object_type="payment",
            object_id=reference,
            details={"amount": str(payment.total)},
            occurred_at=refund.requested_at,
        )
        return refund


def approve_refund(
    service: PaymentService,
    staff: Principal,
    reference: UUID,
) -> RefundRequest:
    with service.sessions.begin() as session:
        payment = service.get_payment(session, reference, lock=True)
        refund = session.get(RefundRequest, reference)
        if refund is None:
            raise PaymentError(404, "refund request not found")
        if refund.approved_at is not None:
            return refund

        wallet = service.ports.wallet
        wallet.lock_payer(session, payment.payer_id)
        wallet.credit_refund(session, payment.payer_id, reference, payment.total, staff.account_id)
        service.ports.fees.reverse(
            session,
            payment.payer_id,
            reference,
            PaymentFee(payment.fee, payment.commission),
            staff.account_id,
        )
        refund.approved_by = staff.account_id
        refund.approved_at = service.clock()
        refund.refunded_amount = payment.total
        record_audit(
            session,
            actor_id=staff.account_id,
            actor_role=staff.role,
            action="FEE_INCOME_REVERSED",
            reason=refund.reason,
            object_type="payment",
            object_id=reference,
            details={"fee": str(payment.fee), "commission": str(payment.commission)},
            occurred_at=refund.approved_at,
        )
        service.add_event(
            session,
            payment,
            "REFUND_APPROVED",
            "support",
            refund.reason,
            actor_id=str(staff.account_id),
            actor_role=staff.role,
        )
        record_audit(
            session,
            actor_id=staff.account_id,
            actor_role=staff.role,
            action="REFUND_APPROVED",
            reason=refund.reason,
            object_type="payment",
            object_id=reference,
            details={"amount": str(payment.total), "payer_id": str(payment.payer_id)},
            occurred_at=refund.approved_at,
        )
        return refund


def _money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))


def daily_totals(service: PaymentService, day: date | None = None) -> dict:
    """FR-28 business-day totals in the configured timezone.

    Completions are bucketed by the payment's final transition time, and refunds approved
    that day reverse fee income and commission. Failures per biller count Failed/Refunded
    outcomes (validation rejections never reached a biller).
    """
    zone = ZoneInfo(service.rules.timezone)
    target = day or service.clock().astimezone(zone).date()
    start = datetime.combine(target, time.min, tzinfo=zone).astimezone(UTC)
    end = datetime.combine(target + timedelta(days=1), time.min, tzinfo=zone).astimezone(UTC)

    with service.sessions() as session:
        count, value, fee, commission = session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(Payment.amount), 0),
                func.coalesce(func.sum(Payment.fee), 0),
                func.coalesce(func.sum(Payment.commission), 0),
            ).where(
                Payment.status == PaymentStatus.COMPLETED,
                Payment.updated_at >= start,
                Payment.updated_at < end,
            )
        ).one()
        reversed_fee, reversed_commission = session.execute(
            select(
                func.coalesce(func.sum(Payment.fee), 0),
                func.coalesce(func.sum(Payment.commission), 0),
            )
            .join(RefundRequest, RefundRequest.reference == Payment.reference)
            .where(RefundRequest.approved_at >= start, RefundRequest.approved_at < end)
        ).one()
        failures = session.execute(
            select(Payment.biller_code, func.count())
            .where(
                Payment.status.in_([PaymentStatus.FAILED, PaymentStatus.REFUNDED]),
                Payment.updated_at >= start,
                Payment.updated_at < end,
            )
            .group_by(Payment.biller_code)
            .order_by(Payment.biller_code)
        ).all()

    return {
        "day": target,
        "timezone": service.rules.timezone,
        "currency": service.rules.currency,
        "payments_count": int(count),
        "payments_value": _money(value),
        "fees_earned": _money(fee) - _money(reversed_fee),
        "commissions_paid": _money(commission) - _money(reversed_commission),
        "failures_by_biller": [
            {"biller_code": biller_code, "count": int(failure_count)}
            for biller_code, failure_count in failures
        ],
    }
