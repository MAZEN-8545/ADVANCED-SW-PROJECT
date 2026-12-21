"""Quote, reserve, dispatch and settle a payment across explicit transaction boundaries."""

import asyncio
import logging
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.biller_integration.base import BillerInquiry, BillerRequest, BillerResult, BillerStatus
from app.biller_integration.callbacks import record_callback
from app.shared.audit import record_audit

from .config import PaymentRules
from .contracts import (
    FeeConfigurationError,
    InquiryRefused,
    PayableService,
    PaymentError,
    PaymentFee,
    PaymentPorts,
    Principal,
)
from .models import KEY_CONSTRAINT, BillInquiry, NotificationOutbox, Payment, PaymentEvent
from .state import PaymentState, PaymentStatus

log = logging.getLogger(__name__)
S = PaymentStatus
CENT = Decimal("0.01")


class CallbackOutcome(StrEnum):
    """Customer-visible acknowledgement for an authenticated biller callback."""

    APPLIED = "APPLIED"
    DUPLICATE_IGNORED = "DUPLICATE_IGNORED"
    RECORDED_PAYMENT_NOT_FOUND = "RECORDED_PAYMENT_NOT_FOUND"


MAX_MONEY = Decimal("999999999999.99")
RESULT_STATES = {S.SENT_TO_BILLER, S.UNKNOWN}
AUDIT_ACTIONS = {
    S.FUNDS_HELD: "PAYMENT_FUNDS_HELD",
    S.SENT_TO_BILLER: "PAYMENT_SENT_TO_BILLER",
    S.COMPLETED: "PAYMENT_COMPLETED",
    S.FAILED: "PAYMENT_FAILED",
    S.UNKNOWN: "PAYMENT_UNKNOWN",
    S.REJECTED: "PAYMENT_REJECTED",
    S.REFUNDED: "PAYMENT_REFUNDED",
}


def utc_now() -> datetime:
    return datetime.now(UTC)


def valid_money(value: Decimal | None, *, allow_zero: bool = False) -> bool:
    lower = 0 if allow_zero else CENT
    return (
        isinstance(value, Decimal)
        and value.is_finite()
        and lower <= value <= MAX_MONEY
        and value == value.quantize(CENT)
    )


class PaymentService:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        ports: PaymentPorts,
        rules: PaymentRules,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.sessions = sessions
        self.ports = ports
        self.rules = rules
        self.clock = clock

    def add_event(
        self,
        session: Session,
        payment: Payment,
        kind: str,
        source: str,
        reason: str | None = None,
        *,
        previous: S | None = None,
        target: S | None = None,
        **details,
    ) -> None:
        session.add(
            PaymentEvent(
                reference=payment.reference,
                kind=kind,
                source=source,
                occurred_at=self.clock(),
                from_status=previous,
                to_status=target,
                reason=reason,
                details=details,
            )
        )

    def _transition(
        self,
        session: Session,
        payment: Payment,
        target: S,
        source: str,
        reason: str,
        *,
        actor: Principal | None = None,
    ) -> None:
        state = PaymentState(payment.status)
        state.transition_to(target)
        previous = payment.status
        self.add_event(
            session,
            payment,
            "STATUS_CHANGE",
            source,
            reason,
            previous=previous,
            target=state.status,
        )
        payment.status = state.status
        payment.updated_at = self.clock()
        if target != S.REFUNDED:
            payment.reason = reason
        record_audit(
            session,
            actor_id=actor.account_id if actor else None,
            actor_role=actor.role if actor else "system",
            action=AUDIT_ACTIONS.get(target, f"PAYMENT_{target.name}"),
            reason=reason,
            object_type="payment",
            object_id=payment.reference,
            details={
                "from_status": previous.value,
                "to_status": target.value,
                "source": source,
            },
            occurred_at=payment.updated_at,
        )

    # It does not send an SMS.
    # it inserts a row into the NotificationOutbox database table
    def _notice(self, session: Session, payment: Payment, kind: str) -> None:
        notice = NotificationOutbox(
            id=uuid4(),
            reference=payment.reference,
            kind=kind,
            # copy the reason from the payment record to the notification
            # this prevents a payment from being updated without its notification
            # request being recorded
            reason=payment.reason,
            due_at=self.clock(),
        )
        session.add(notice)
        record_audit(
            session,
            actor_id=None,
            actor_role="system",
            action="NOTIFICATION_QUEUED",
            object_type="payment",
            object_id=payment.reference,
            details={"notification_id": str(notice.id), "kind": kind},
            occurred_at=notice.due_at,
        )

    def get_payment(self, session: Session, reference: UUID, *, lock=False) -> Payment:
        payment = session.get(Payment, reference, with_for_update=lock)
        if payment is None:
            raise PaymentError(404, "payment not found")
        return payment

    async def _inquire_bill(self, service: PayableService) -> BillerInquiry:
        try:
            result = await asyncio.wait_for(
                self.ports.billers.inquire(service),
                self.rules.billers.live_timeout_seconds,
            )
        except InquiryRefused as error:
            raise PaymentError(422, str(error)) from error
        except TimeoutError as error:
            log.warning("Bill inquiry timed out for %s", service.biller_code)
            raise PaymentError(504, "biller inquiry timed out") from error
        except Exception as error:
            log.exception("Bill inquiry failed for %s", service.biller_code)
            raise PaymentError(502, "biller inquiry unavailable") from error
        if isinstance(result, Decimal):
            result = BillerInquiry(amount=result)
        if not isinstance(result, BillerInquiry) or not valid_money(result.amount):
            log.error("Invalid bill amount from %s", service.biller_code)
            raise PaymentError(502, "invalid amount from biller")
        customer_name = result.customer_name
        if isinstance(customer_name, str):
            customer_name = customer_name.strip()[:200] or None
        else:
            customer_name = None
        currency = result.currency
        if isinstance(currency, str):
            currency = currency.strip().upper()[:3] or None
        else:
            currency = None
        return BillerInquiry(
            amount=result.amount,
            customer_name=customer_name,
            currency=currency,
        )

    async def _inquire_amount(self, service: PayableService) -> Decimal:
        return (await self._inquire_bill(service)).amount

    def _payable(self, service_id: str, fields: dict[str, str]) -> PayableService:
        with self.sessions() as session:
            return self.ports.catalog.payable(session, service_id, fields)

    def _ensure_biller_supported(self, biller_code: str) -> None:
        """Reject billers that have no registered integration adapter."""
        checker = getattr(self.ports.billers, "supports_biller", None)
        if callable(checker) and not checker(biller_code):
            raise PaymentError(
                422,
                f"Biller {biller_code!r} has no payment integration adapter; "
                "integration work is required before this service can be paid.",
            )

    async def inquire(
        self,
        payer: Principal,
        service_id: str,
        fields: dict[str, str],
        amount: Decimal | None,
    ) -> BillInquiry:
        service = await run_in_threadpool(self._payable, service_id, fields)
        self._ensure_biller_supported(service.biller_code)
        if service.customer_sets_amount:
            if not valid_money(amount):
                raise PaymentError(422, "a valid top-up amount is required")
            inquiry_details = BillerInquiry(amount=amount)
        else:
            if amount is not None:
                raise PaymentError(422, "the amount for this service is set by the biller")
            inquiry_details = await self._inquire_bill(service)
            amount = inquiry_details.amount
        return await run_in_threadpool(
            self._save_inquiry,
            payer,
            service,
            fields,
            amount,
            inquiry_details.customer_name,
            inquiry_details.currency,
        )

    def _save_inquiry(
        self,
        payer: Principal,
        service: PayableService,
        fields: dict[str, str],
        amount: Decimal,
        customer_name: str | None = None,
        currency: str | None = None,
    ) -> BillInquiry:
        with self.sessions.begin() as session:
            try:
                prices = self.ports.fees.quote(session, service, amount, payer)
            except FeeConfigurationError as error:
                raise PaymentError(
                    422,
                    f"No fee rule is configured for service {service.service_id!r} "
                    f"(biller {service.biller_code!r}). An administrator must configure "
                    "a fee rule before payments can be accepted.",
                ) from error
            if (
                not valid_money(prices.fee, allow_zero=True)
                or not valid_money(prices.commission, allow_zero=True)
                or prices.commission > prices.fee
                or not valid_money(amount + prices.fee)
            ):
                raise ValueError("Fee service returned an invalid monetary quote")
            inquiry = BillInquiry(
                reference=uuid4(),
                payer_id=payer.account_id,
                service_id=service.service_id,
                biller_code=service.biller_code,
                customer_identifier=service.customer_identifier,
                customer_sets_amount=service.customer_sets_amount,
                fields=fields,
                customer_name=customer_name,
                currency=currency,
                amount=amount.quantize(CENT),
                fee=prices.fee.quantize(CENT),
                commission=prices.commission.quantize(CENT),
                expires_at=self.clock() + timedelta(minutes=self.rules.inquiry_validity_minutes),
            )
            session.add(inquiry)
            return inquiry

    def _checked_inquiry(self, session: Session, payer: Principal, reference: UUID) -> BillInquiry:
        inquiry = session.get(BillInquiry, reference)
        if inquiry is None or inquiry.payer_id != payer.account_id:
            raise PaymentError(404, "inquiry not found")
        if inquiry.expires_at <= self.clock():
            raise PaymentError(409, "inquiry expired; request a new quote")
        service = self.ports.catalog.payable(session, inquiry.service_id, inquiry.fields)
        if service != self._quoted_service(inquiry):
            raise PaymentError(409, "biller service changed; request a new quote")
        return inquiry

    @staticmethod
    def _quoted_service(inquiry: BillInquiry) -> PayableService:
        return PayableService(
            inquiry.service_id,
            inquiry.biller_code,
            inquiry.customer_identifier,
            inquiry.customer_sets_amount,
        )

    def _load_inquiry(self, payer: Principal, reference: UUID) -> BillInquiry:
        with self.sessions() as session:
            return self._checked_inquiry(session, payer, reference)

    @staticmethod
    def _replay(
        session: Session,
        payer: Principal,
        key: str,
        inquiry_reference: UUID,
    ) -> Payment | None:
        payment = session.scalar(
            select(Payment).where(
                Payment.payer_id == payer.account_id,
                Payment.idempotency_key == key,
            )
        )
        # The UUID is the entire validated request body, so it is a lossless fingerprint.
        if payment is not None and payment.inquiry_reference != inquiry_reference:
            raise PaymentError(409, "idempotency key already used for a different request")
        return payment

    def _find_replay(self, payer: Principal, key: str, inquiry_reference: UUID) -> Payment | None:
        with self.sessions() as session:
            return self._replay(session, payer, key, inquiry_reference)

    async def confirm(self, payer: Principal, inquiry_reference: UUID, key: str) -> Payment:
        replay = await run_in_threadpool(self._find_replay, payer, key, inquiry_reference)
        if replay is not None:
            return replay
        try:
            inquiry = await run_in_threadpool(self._load_inquiry, payer, inquiry_reference)
            service = self._quoted_service(inquiry)
            self._ensure_biller_supported(service.biller_code)
            if not inquiry.customer_sets_amount:
                current = await self._inquire_amount(service)
                if current != inquiry.amount:
                    raise PaymentError(409, "bill amount changed; request a new quote")
            payment, created = await run_in_threadpool(self._reserve, payer, inquiry, key)
        except PaymentError:
            replay = await run_in_threadpool(self._find_replay, payer, key, inquiry_reference)
            if replay is not None:
                return replay
            raise
        if created and payment.status == S.FUNDS_HELD:
            return await self.send(payment.reference, actor=payer)
        return payment

    def _reserve(self, payer: Principal, inquiry: BillInquiry, key: str) -> tuple[Payment, bool]:
        with self.sessions.begin() as session:
            now = self.clock()
            dialect = session.get_bind().dialect.name
            insert_fn = pg_insert if dialect == "postgresql" else sqlite_insert
            conflict_target = (
                {"constraint": KEY_CONSTRAINT}
                if dialect == "postgresql"
                else {"index_elements": ["payer_id", "idempotency_key"]}
            )
            statement = (
                insert_fn(Payment)
                .values(
                    reference=uuid4(),
                    payer_id=payer.account_id,
                    idempotency_key=key,
                    inquiry_reference=inquiry.reference,
                    biller_code=inquiry.biller_code,
                    amount=inquiry.amount,
                    fee=inquiry.fee,
                    commission=inquiry.commission,
                    status=S.INITIATED,
                    created_at=now,
                    updated_at=now,
                )
                .on_conflict_do_nothing(**conflict_target)
                .returning(Payment)
            )
            payment = session.scalars(statement).one_or_none()
            if payment is None:
                replay = self._replay(session, payer, key, inquiry.reference)
                if replay is None:
                    raise RuntimeError("idempotency winner disappeared")
                return replay, False

            self._checked_inquiry(session, payer, inquiry.reference)
            self.add_event(session, payment, "STATUS_CHANGE", "payment", target=S.INITIATED)
            wallet = self.ports.wallet
            wallet.lock_payer(session, payer.account_id)
            rejection = self.ports.fraud.rejection_reason(
                session,
                payer,
                payment.reference,
                payment.amount,
            )
            if rejection is None and not wallet.hold(
                session,
                payer.account_id,
                payment.reference,
                payment.total,
            ):
                rejection = "insufficient funds"
            if rejection is None:
                self._transition(
                    session, payment, S.FUNDS_HELD, "payment", "funds held", actor=payer
                )
            else:
                self._transition(session, payment, S.REJECTED, "payment", rejection, actor=payer)
            return payment, True

    def _mark_sent(
        self, reference: UUID, actor: Principal | None = None
    ) -> tuple[Payment, BillerRequest | None]:
        with self.sessions.begin() as session:
            payment = self.get_payment(session, reference, lock=True)
            if payment.status != S.FUNDS_HELD:
                return payment, None
            inquiry = session.get(BillInquiry, payment.inquiry_reference)
            payment.biller_deadline = self.clock() + timedelta(
                seconds=self.rules.billers.live_timeout_seconds,
            )
            self._transition(
                session,
                payment,
                S.SENT_TO_BILLER,
                "payment",
                "dispatching to biller",
                actor=actor,
            )
            self.add_event(session, payment, "BILLER_CALL", "payment", operation="pay")
            return payment, BillerRequest(
                str(reference), inquiry.customer_identifier, payment.amount
            )

    async def send(self, reference: UUID, actor: Principal | None = None) -> Payment:
        payment, request = await run_in_threadpool(self._mark_sent, reference, actor)
        if request is None:
            return payment
        result = await self.call_biller(
            reference, self.ports.billers.pay(payment.biller_code, request)
        )
        return await run_in_threadpool(
            self.record_result, reference, payment.biller_code, result, "biller"
        )

    async def call_biller(
        self,
        reference: UUID,
        operation: Coroutine[Any, Any, BillerResult],
    ) -> BillerResult:
        try:
            result = await asyncio.wait_for(operation, self.rules.billers.live_timeout_seconds)
        except TimeoutError:
            log.warning("Biller operation timed out for payment %s", reference)
            return BillerResult(str(reference), BillerStatus.UNKNOWN, reason="biller timeout")
        except Exception:
            log.exception("Biller operation raised for payment %s", reference)
            return BillerResult(str(reference), BillerStatus.UNKNOWN, reason="biller unavailable")
        if (
            not isinstance(result, BillerResult)
            or result.payment_ref != str(reference)
            or not isinstance(result.status, BillerStatus)
            or any(
                value is not None and not isinstance(value, str)
                for value in (result.biller_ref, result.reason, result.error_code)
            )
            or (result.biller_ref is not None and not 1 <= len(result.biller_ref) <= 200)
        ):
            log.error("Bad biller result for payment %s", reference)
            return BillerResult(
                str(reference), BillerStatus.UNKNOWN, reason="invalid biller result"
            )
        return result

    def record_result(
        self,
        reference: UUID,
        biller_code: str,
        result: BillerResult,
        source: str,
    ) -> Payment:
        """Apply a normalized biller response or an authoritative callback/settlement."""
        with self.sessions.begin() as session:
            payment = self.get_payment(session, reference, lock=True)
            self.apply_result(session, payment, biller_code, result, source)
            return payment

    def process_callback(
        self,
        reference: str,
        biller_code: str,
        result: BillerResult,
        payload: dict,
    ) -> CallbackOutcome:
        """Record a raw callback once and apply its result in one owned transaction."""
        with self.sessions.begin() as session:
            record = record_callback(
                session,
                biller_code=biller_code,
                external_ref=result.biller_ref or "",
                paylink_reference=reference,
                status=result.status.value,
                payload=payload,
            )
            if not record.inserted:
                return CallbackOutcome.DUPLICATE_IGNORED
            try:
                payment_reference = UUID(reference)
            except ValueError:
                log.warning("Callback payment not found: ref=%s", reference)
                return CallbackOutcome.RECORDED_PAYMENT_NOT_FOUND
            payment = session.get(Payment, payment_reference, with_for_update=True)
            if payment is None:
                log.warning("Callback payment not found: ref=%s", reference)
                return CallbackOutcome.RECORDED_PAYMENT_NOT_FOUND
            if result.payment_ref != str(payment_reference):
                result = BillerResult(
                    str(payment_reference),
                    result.status,
                    result.biller_ref,
                    result.error_code,
                    result.reason,
                )
            self.apply_result(session, payment, biller_code, result, "callback")
            return CallbackOutcome.APPLIED

    def apply_result(
        self,
        session: Session,
        payment: Payment,
        biller_code: str,
        result: BillerResult,
        source: str,
        actor: Principal | None = None,
    ) -> None:
        if payment.biller_code != biller_code or str(payment.reference) != result.payment_ref:
            raise PaymentError(409, "biller result does not identify this payment")
        if payment.biller_reference and result.biller_ref not in (None, payment.biller_reference):
            if source not in {"biller", "requery"}:
                raise PaymentError(409, "biller reference does not match this payment")
            log.error("Mismatched biller reference for payment %s", payment.reference)
            result = BillerResult(
                str(payment.reference), BillerStatus.UNKNOWN, reason="biller reference mismatch"
            )
        details = {
            "status": result.status,
            "biller_reference": result.biller_ref,
            "error_code": result.error_code,
        }
        if payment.status not in RESULT_STATES:
            self.add_event(session, payment, "BILLER_RESULT_IGNORED", source, **details)
            return
        reason = result.reason[:200] if result.reason else None
        self.add_event(session, payment, "BILLER_RESULT", source, reason, **details)
        if result.biller_ref:
            payment.biller_reference = result.biller_ref
        if result.status == BillerStatus.PENDING and payment.status == S.SENT_TO_BILLER:
            payment.biller_deadline = self.clock() + timedelta(
                minutes=self.rules.billers.async_timeout_minutes,
            )
        elif result.status == BillerStatus.UNKNOWN and payment.status == S.SENT_TO_BILLER:
            self.mark_unknown(
                session, payment, source, reason or "biller result uncertain", actor=actor
            )
        elif result.status in (BillerStatus.SUCCESS, BillerStatus.FAILED):
            self._settle(session, payment, result.status, source, reason, actor=actor)

    def mark_unknown(
        self,
        session: Session,
        payment: Payment,
        source: str,
        reason: str,
        *,
        actor: Principal | None = None,
    ) -> None:
        self._transition(session, payment, S.UNKNOWN, source, reason, actor=actor)
        payment.biller_deadline = None
        payment.unknown_at = payment.updated_at
        payment.retry_minutes = list(self.rules.billers.unknown_retry_minutes)
        payment.next_query_at = payment.unknown_at + timedelta(minutes=payment.retry_minutes[0])
        self._notice(session, payment, "payment.unknown")

    def _settle(
        self,
        session: Session,
        payment: Payment,
        status: BillerStatus,
        source: str,
        reason: str | None,
        *,
        actor: Principal | None = None,
    ) -> None:
        wallet = self.ports.wallet
        wallet.lock_payer(session, payment.payer_id)
        if status == BillerStatus.SUCCESS:
            wallet.capture(session, payment.payer_id, payment.reference, payment.total)
            self.ports.fees.settle(
                session,
                payment.payer_id,
                payment.reference,
                PaymentFee(payment.fee, payment.commission),
            )
            self._transition(session, payment, S.COMPLETED, source, "biller confirmed", actor=actor)
            record_audit(
                session,
                actor_id=None,
                actor_role="system",
                action="FEE_INCOME_RECORDED",
                reason="biller confirmed",
                object_type="payment",
                object_id=payment.reference,
                details={
                    "fee": str(payment.fee),
                    "commission": str(payment.commission),
                },
                occurred_at=payment.updated_at,
            )
            self._notice(session, payment, "payment.completed")
        else:
            self._transition(
                session,
                payment,
                S.FAILED,
                source,
                reason or "biller refused payment",
                actor=actor,
            )
            wallet.release(session, payment.payer_id, payment.reference, payment.total)
            self._transition(session, payment, S.REFUNDED, source, "hold released", actor=actor)
            self._notice(session, payment, "payment.failed")
        payment.biller_deadline = None
        payment.next_query_at = None
        payment.query_lease_until = None
        payment.query_token = None
