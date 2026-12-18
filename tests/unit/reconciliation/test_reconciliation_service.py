"""Reconciliation service, persistence and support-review tests (US-31, US-36)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.payment_processing.config import PaymentRules
from app.payment_processing.contracts import Principal
from app.payment_processing.models import Payment, PaymentEvent
from app.payment_processing.service import PaymentService
from app.payment_processing.state import PaymentStatus
from app.reconciliation import (
    DifferenceAlreadyReviewedError,
    DifferenceNotFoundError,
    DifferenceStatus,
    DifferenceType,
    InvalidReviewNoteError,
    InvalidSettlementError,
    InvalidSettlementFileError,
    ReconciliationService,
    ReportNotFoundError,
    UnknownBillerError,
)
from app.reconciliation.models import (
    ReconciliationDifference,
    ReconciliationReport,
    SettlementFile,
    SettlementRecord,
)
from app.shared.audit import AuditEntry

NOW = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
TODAY = NOW.date()
HEADER = "biller_reference,paylink_reference,amount,status,paid_at"


def _csv(*rows: str) -> str:
    return "\n".join([HEADER, *rows]) + "\n"


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


class Wallet:
    def __init__(self):
        self.captures = []
        self.releases = []
        self.locks = []

    def lock_payer(self, _session, payer):
        self.locks.append(payer)

    def capture(self, _session, payer, reference, total):
        self.captures.append((payer, reference, total))

    def release(self, _session, payer, reference, total):
        self.releases.append((payer, reference, total))


class Fees:
    def __init__(self):
        self.settled = []

    def settle(self, _session, payer, reference, fee):
        self.settled.append((payer, reference, fee))


def _payment(
    session,
    *,
    status=PaymentStatus.COMPLETED,
    amount="100.00",
    biller_code="ELECTROCO",
    biller_reference=None,
    created_at=NOW,
    reference=None,
    fee="2.50",
    commission="0.00",
):
    reference = reference or uuid4()
    payment = Payment(
        reference=reference,
        payer_id=uuid4(),
        inquiry_reference=uuid4(),
        idempotency_key=str(reference),
        biller_code=biller_code,
        biller_reference=biller_reference,
        amount=Decimal(amount),
        fee=Decimal(fee),
        commission=Decimal(commission),
        status=status,
        created_at=created_at,
        updated_at=created_at,
    )
    session.add(payment)
    session.flush()
    return payment


def _setup(sessions, clock=None):
    clock = clock or Clock()
    wallet, fees = Wallet(), Fees()
    ports = SimpleNamespace(wallet=wallet, fees=fees)
    payment_service = PaymentService(
        sessions,
        ports,
        PaymentRules.load(),
        clock=clock,
    )
    service = ReconciliationService(payment_service, clock=clock)
    return service, payment_service, wallet, fees, clock


def _run(session, service, *rows, **kwargs):
    values = {
        "biller_code": "ELECTROCO",
        "settlement_date": TODAY,
        "file_name": "electroco-2026-12-18.csv",
        "csv_text": _csv(*rows),
    }
    values.update(kwargs)
    return service.reconcile(session, **values)


def test_hard_case_7_failed_payment_listed_as_success_is_only_flagged(sessions):
    service, payment_service, wallet, fees, _ = _setup(sessions)
    with sessions() as session:
        payment = _payment(session, status=PaymentStatus.FAILED, biller_reference="B-1")
        session.commit()

        report = _run(
            session,
            service,
            f"B-1,{payment.reference},100.00,SUCCESS,2026-12-18T09:00:00Z",
        )
        session.commit()

        assert payment.status == PaymentStatus.FAILED
        assert wallet.captures == [] and wallet.releases == [] and fees.settled == []
        [difference] = report.differences
        assert difference.type is DifferenceType.STATUS_MISMATCH
        assert difference.status is DifferenceStatus.OPEN
        assert difference.paylink_reference == str(payment.reference)
        assert difference.biller_reference == "B-1"
        assert difference.our_status == "Failed"
        assert difference.biller_status == "SUCCESS"
        assert difference.our_amount == Decimal("100.00")
        assert difference.settlement_amount == Decimal("100.00")
        assert difference.review_note is None
        assert difference.reviewed_at is None

        settlement_file = session.get(SettlementFile, report.file_id)
        assert settlement_file is not None
        assert settlement_file.biller_code == "ELECTROCO"
        assert settlement_file.settlement_date == TODAY
        assert settlement_file.file_name == "electroco-2026-12-18.csv"
        records = session.scalars(
            select(SettlementRecord).where(SettlementRecord.file_id == settlement_file.id)
        ).all()
        assert len(records) == 1
        assert records[0].matched_payment_id == payment.reference
        assert records[0].biller_status == "SUCCESS"
        assert records[0].result == "MATCHED"

        audits = session.scalars(
            select(AuditEntry).where(AuditEntry.action == "RECONCILIATION_REPORT_GENERATED")
        ).all()
        assert len(audits) == 1
        assert audits[0].object_id == str(report.id)
        assert audits[0].actor_role == "system"


def test_unknown_payment_listed_as_success_is_completed_with_reconciliation_evidence(sessions):
    service, _payment_service, wallet, fees, _ = _setup(sessions)
    with sessions() as session:
        payment = _payment(
            session,
            status=PaymentStatus.UNKNOWN,
            biller_reference="B-1",
            fee="2.50",
            commission="1.00",
        )
        session.commit()

        report = _run(
            session,
            service,
            f"B-1,{payment.reference},100.00,SUCCESS,2026-12-18T09:00:00Z",
        )
        session.commit()

        assert payment.status == PaymentStatus.COMPLETED
        assert report.differences == []
        assert wallet.captures == [(payment.payer_id, payment.reference, Decimal("102.50"))]
        assert wallet.releases == []
        assert len(fees.settled) == 1

        events = session.scalars(
            select(PaymentEvent)
            .where(PaymentEvent.reference == payment.reference)
            .order_by(PaymentEvent.id)
        ).all()
        assert any(
            event.source == "reconciliation"
            and event.from_status == PaymentStatus.UNKNOWN
            and event.to_status == PaymentStatus.COMPLETED
            for event in events
        )
        record = session.scalar(
            select(SettlementRecord).where(SettlementRecord.matched_payment_id == payment.reference)
        )
        assert record is not None and record.result == "AUTO_COMPLETED"


def test_unknown_payment_listed_as_failed_is_refunded_through_failed(sessions):
    service, _payment_service, wallet, fees, _ = _setup(sessions)
    with sessions() as session:
        payment = _payment(session, status=PaymentStatus.UNKNOWN, biller_reference="B-1")
        session.commit()

        report = _run(
            session,
            service,
            f"B-1,{payment.reference},100.00,FAILED,",
        )
        session.commit()

        assert payment.status == PaymentStatus.REFUNDED
        assert report.differences == []
        assert wallet.captures == []
        assert wallet.releases == [(payment.payer_id, payment.reference, Decimal("102.50"))]
        assert fees.settled == []
        events = session.scalars(
            select(PaymentEvent)
            .where(PaymentEvent.reference == payment.reference)
            .order_by(PaymentEvent.id)
        ).all()
        transitions = [
            (event.from_status, event.to_status)
            for event in events
            if event.kind == "STATUS_CHANGE"
        ]
        assert transitions == [
            ("Unknown", "Failed"),
            ("Failed", "Refunded"),
        ]
        assert all(event.source == "reconciliation" for event in events)


def test_unknown_payment_with_amount_mismatch_is_not_auto_completed(sessions):
    service, _payment_service, wallet, fees, _ = _setup(sessions)
    with sessions() as session:
        payment = _payment(session, status=PaymentStatus.UNKNOWN, biller_reference="B-1")
        session.commit()

        report = _run(
            session,
            service,
            f"B-1,{payment.reference},99.99,SUCCESS,2026-12-18T09:00:00Z",
        )
        session.commit()

        assert payment.status == PaymentStatus.UNKNOWN
        assert wallet.captures == [] and fees.settled == []
        assert {difference.type for difference in report.differences} == {
            DifferenceType.STATUS_MISMATCH,
            DifferenceType.AMOUNT_MISMATCH,
        }
        assert all(difference.status is DifferenceStatus.OPEN for difference in report.differences)
        record = session.scalar(
            select(SettlementRecord).where(SettlementRecord.matched_payment_id == payment.reference)
        )
        assert record is not None and record.result == "FLAGGED"


def test_unknown_payment_with_conflicting_biller_reference_is_not_auto_completed(sessions):
    service, _payment_service, wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        payment = _payment(
            session,
            status=PaymentStatus.UNKNOWN,
            biller_reference="B-1",
        )
        session.commit()

        report = _run(
            session,
            service,
            f"B-OTHER,{payment.reference},100.00,SUCCESS,2026-12-18T09:00:00Z",
        )
        session.commit()

        assert payment.status == PaymentStatus.UNKNOWN
        assert wallet.captures == []
        assert {difference.type for difference in report.differences} == {
            DifferenceType.STATUS_MISMATCH,
            DifferenceType.REFERENCE_MISMATCH,
        }


def test_unknown_payment_missing_from_complete_verified_file_is_refunded(sessions):
    service, _payment_service, wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        payment = _payment(session, status=PaymentStatus.UNKNOWN, biller_reference="B-1")
        session.commit()

        report = _run(session, service)
        session.commit()

        assert payment.status == PaymentStatus.REFUNDED
        assert report.differences == []
        assert wallet.releases == [(payment.payer_id, payment.reference, Decimal("102.50"))]
        audit = session.scalar(
            select(AuditEntry).where(
                AuditEntry.object_type == "payment",
                AuditEntry.object_id == str(payment.reference),
                AuditEntry.action == "PAYMENT_FAILED",
            )
        )
        assert audit is not None
        assert audit.details["source"] == "reconciliation"


@pytest.mark.parametrize(
    "flags",
    [
        {"complete": False, "verified": True},
        {"complete": True, "verified": False},
        {"complete": False, "verified": False},
    ],
)
def test_missing_rows_in_incomplete_or_unverified_file_never_fail_unknown_or_flag_completed(
    sessions, flags
):
    service, _payment_service, wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        unknown = _payment(
            session,
            status=PaymentStatus.UNKNOWN,
            biller_reference="B-1",
        )
        completed = _payment(
            session,
            status=PaymentStatus.COMPLETED,
            biller_reference="B-2",
        )
        session.commit()

        report = _run(session, service, **flags)
        session.commit()

        assert unknown.status == PaymentStatus.UNKNOWN
        assert completed.status == PaymentStatus.COMPLETED
        assert wallet.releases == [] and wallet.captures == []
        assert report.differences == []


def test_unverified_file_does_not_auto_complete_listed_unknown_but_flags_difference(sessions):
    service, _payment_service, wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        payment = _payment(session, status=PaymentStatus.UNKNOWN, biller_reference="B-1")
        session.commit()

        report = _run(
            session,
            service,
            f"B-1,{payment.reference},100.00,SUCCESS,2026-12-18T09:00:00Z",
            verified=False,
        )
        session.commit()

        assert payment.status == PaymentStatus.UNKNOWN
        assert wallet.captures == []
        [difference] = report.differences
        assert difference.type is DifferenceType.STATUS_MISMATCH


def test_incomplete_file_still_uses_explicit_listed_success_evidence(sessions):
    service, _payment_service, wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        payment = _payment(session, status=PaymentStatus.UNKNOWN, biller_reference="B-1")
        session.commit()

        report = _run(
            session,
            service,
            f"B-1,{payment.reference},100.00,SUCCESS,2026-12-18T09:00:00Z",
            complete=False,
        )
        session.commit()

        assert payment.status == PaymentStatus.COMPLETED
        assert len(wallet.captures) == 1
        assert report.differences == []


def test_completed_payment_missing_from_file_is_flagged_only(sessions):
    service, _payment_service, _wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        payment = _payment(session, status=PaymentStatus.COMPLETED, biller_reference="B-1")
        session.commit()

        report = _run(session, service)
        session.commit()

        assert payment.status == PaymentStatus.COMPLETED
        [difference] = report.differences
        assert difference.type is DifferenceType.MISSING_IN_SETTLEMENT
        assert difference.paylink_reference == str(payment.reference)
        assert difference.our_status == "Completed"
        assert difference.biller_status is None
        assert difference.settlement_amount is None


def test_unknown_reference_in_settlement_file_is_flagged(sessions):
    service, _payment_service, _wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        report = _run(
            session,
            service,
            "B-X,PL-UNKNOWN,55.00,SUCCESS,2026-12-18T09:00:00Z",
        )
        session.commit()

        [difference] = report.differences
        assert difference.type is DifferenceType.MISSING_IN_PAYLINK
        assert difference.paylink_reference == "PL-UNKNOWN"
        assert difference.biller_reference == "B-X"
        assert difference.our_status is None
        assert difference.biller_status == "SUCCESS"
        assert difference.settlement_amount == Decimal("55.00")
        record = session.scalar(
            select(SettlementRecord).where(SettlementRecord.file_id == report.file_id)
        )
        assert record is not None and record.matched_payment_id is None
        assert record.result == "UNMATCHED"


def test_duplicate_settlement_reference_is_flagged_and_never_auto_completes(sessions):
    service, _payment_service, wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        payment = _payment(session, status=PaymentStatus.UNKNOWN, biller_reference="B-1")
        session.commit()

        report = _run(
            session,
            service,
            f"B-1,{payment.reference},100.00,SUCCESS,2026-12-18T09:00:00Z",
            f"B-1,{payment.reference},100.00,FAILED,",
        )
        session.commit()

        assert payment.status == PaymentStatus.UNKNOWN
        assert wallet.captures == []
        kinds = {difference.type for difference in report.differences}
        assert DifferenceType.DUPLICATE_IN_FILE in kinds
        assert DifferenceType.STATUS_MISMATCH in kinds


def test_matches_by_biller_reference_and_amount_when_paylink_reference_is_not_a_uuid(sessions):
    service, _payment_service, _wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        payment = _payment(
            session,
            status=PaymentStatus.COMPLETED,
            biller_reference="B-77",
            amount="100.00",
        )
        session.commit()

        report = _run(
            session,
            service,
            "B-77,PL-DISPLAY-77,100.00,SUCCESS,2026-12-18T09:00:00Z",
        )
        session.commit()

        assert report.differences == []
        record = session.scalar(
            select(SettlementRecord).where(SettlementRecord.file_id == report.file_id)
        )
        assert record is not None
        assert record.matched_payment_id == payment.reference
        assert record.paylink_reference == "PL-DISPLAY-77"


def test_unique_biller_reference_with_wrong_amount_flags_amount_mismatch(sessions):
    service, _payment_service, wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        payment = _payment(
            session,
            status=PaymentStatus.UNKNOWN,
            biller_reference="B-88",
            amount="100.00",
        )
        session.commit()

        report = _run(
            session,
            service,
            "B-88,PL-DISPLAY-88,99.00,SUCCESS,2026-12-18T09:00:00Z",
            complete=False,
        )
        session.commit()

        assert payment.status == PaymentStatus.UNKNOWN
        assert wallet.captures == []
        assert {difference.type for difference in report.differences} == {
            DifferenceType.STATUS_MISMATCH,
            DifferenceType.AMOUNT_MISMATCH,
        }


def test_ambiguous_biller_reference_match_is_not_guessed(sessions):
    service, _payment_service, _wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        _payment(
            session,
            status=PaymentStatus.COMPLETED,
            biller_reference="B-SAME",
            amount="100.00",
        )
        _payment(
            session,
            status=PaymentStatus.COMPLETED,
            biller_reference="B-SAME",
            amount="100.00",
        )
        session.commit()

        report = _run(
            session,
            service,
            "B-SAME,PL-DISPLAY-77,100.00,SUCCESS,2026-12-18T09:00:00Z",
        )
        session.commit()

        assert any(
            difference.type is DifferenceType.MISSING_IN_PAYLINK
            for difference in report.differences
        )


def test_review_difference_records_identity_note_and_audit_without_changing_payment(sessions):
    service, _payment_service, _wallet, _fees, clock = _setup(sessions)
    with sessions() as session:
        payment = _payment(session, status=PaymentStatus.FAILED, biller_reference="B-1")
        session.commit()
        report = _run(
            session,
            service,
            f"B-1,{payment.reference},100.00,SUCCESS,2026-12-18T09:00:00Z",
        )
        session.commit()
        difference_id = report.differences[0].id
        reviewer = Principal(uuid4(), "support")
        clock.now += timedelta(minutes=5)

        reviewed = service.review_difference(
            session,
            difference_id,
            note="  biller corrected the file; no payment change  ",
            reviewer=reviewer,
        )
        session.commit()

        loaded = session.get(ReconciliationDifference, difference_id)
        assert loaded is not None
        assert loaded.status is DifferenceStatus.REVIEWED
        assert loaded.review_note == "biller corrected the file; no payment change"
        assert loaded.reviewed_by == reviewer.account_id
        assert loaded.reviewed_at is not None
        assert payment.status == PaymentStatus.FAILED
        assert reviewed.id == difference_id
        audit = session.scalar(
            select(AuditEntry).where(AuditEntry.action == "RECONCILIATION_DIFFERENCE_REVIEWED")
        )
        assert audit is not None
        assert audit.actor_id == reviewer.account_id
        assert audit.actor_role == "support"
        assert audit.object_id == str(difference_id)
        assert audit.reason == "biller corrected the file; no payment change"
        assert audit.details["note"] == "biller corrected the file; no payment change"
        assert audit.details["payment_reference"] == str(payment.reference)


def test_review_rejects_blank_note_second_review_and_unknown_difference(sessions):
    service, _payment_service, _wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        report = _run(session, service, "B-1,PL-1,10.00,SUCCESS,2026-12-18T09:00:00Z")
        session.flush()
        difference_id = report.differences[0].id
        reviewer = Principal(uuid4(), "support")

        for invalid in ("", "   ", "x" * 1001, None):
            with pytest.raises(InvalidReviewNoteError):
                service.review_difference(session, difference_id, note=invalid, reviewer=reviewer)

        service.review_difference(session, difference_id, note="checked", reviewer=reviewer)
        with pytest.raises(DifferenceAlreadyReviewedError):
            service.review_difference(session, difference_id, note="again", reviewer=reviewer)
        with pytest.raises(DifferenceNotFoundError):
            service.review_difference(session, uuid4(), note="missing", reviewer=reviewer)


def test_get_report_and_list_reports_return_sorted_differences_and_404(sessions):
    service, _payment_service, _wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        report = _run(
            session,
            service,
            "B-2,PL-Z,20.00,SUCCESS,2026-12-18T09:00:00Z",
            "B-1,PL-A,10.00,SUCCESS,2026-12-18T09:00:00Z",
        )
        session.flush()
        loaded = service.get_report(session, report.id)
        assert [item.paylink_reference for item in loaded.differences] == ["PL-A", "PL-Z"]
        listed = service.list_reports(session)
        assert [item.id for item in listed] == [report.id]
        with pytest.raises(ReportNotFoundError):
            service.get_report(session, uuid4())


def test_invalid_settlement_inputs_are_rejected_before_persisting(sessions):
    service, _payment_service, _wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        with pytest.raises(InvalidSettlementFileError) as error:
            _run(session, service, "B-1,PL-1,10.0,SUCCESS,")
        assert error.value.line_number == 2

        with pytest.raises(InvalidSettlementFileError) as error:
            _run(session, service, "B-1,PL-1,0.00,SUCCESS,")
        assert error.value.line_number == 2

        with pytest.raises(UnknownBillerError):
            _run(session, service, biller_code="NOT_A_BILLER")
        with pytest.raises(InvalidSettlementError):
            _run(session, service, settlement_date="not-a-date")
        assert session.scalars(select(ReconciliationReport)).all() == []
        assert session.scalars(select(SettlementFile)).all() == []


def test_service_uses_caller_transaction_and_does_not_commit(sessions):
    service, _payment_service, wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        payment = _payment(session, status=PaymentStatus.UNKNOWN, biller_reference="B-1")
        reference = payment.reference
        session.commit()

        _run(
            session,
            service,
            f"B-1,{reference},100.00,SUCCESS,2026-12-18T09:00:00Z",
        )
        session.rollback()

    with sessions() as session:
        assert session.get(Payment, reference).status == PaymentStatus.UNKNOWN
        assert session.scalars(select(ReconciliationReport)).all() == []
        assert session.scalars(select(SettlementFile)).all() == []
        assert (
            session.scalars(
                select(AuditEntry).where(AuditEntry.action == "RECONCILIATION_REPORT_GENERATED")
            ).all()
            == []
        )
    assert len(wallet.captures) == 1  # port side effect was in the rolled-back transaction


def test_rerunning_settlement_file_is_idempotent_for_payment_state(sessions):
    service, _payment_service, wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        payment = _payment(session, status=PaymentStatus.UNKNOWN, biller_reference="B-1")
        session.commit()
        row = f"B-1,{payment.reference},100.00,SUCCESS,2026-12-18T09:00:00Z"

        first = _run(session, service, row)
        session.commit()
        second = _run(session, service, row)
        session.commit()

        assert payment.status == PaymentStatus.COMPLETED
        assert first.differences == [] and second.differences == []
        assert len(wallet.captures) == 1
        events = session.scalars(
            select(PaymentEvent).where(
                PaymentEvent.reference == payment.reference,
                PaymentEvent.kind == "STATUS_CHANGE",
            )
        ).all()
        assert len(events) == 1


def test_reconciliation_ignores_payments_for_other_billers(sessions):
    service, _payment_service, _wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        other = _payment(
            session,
            status=PaymentStatus.COMPLETED,
            biller_code="AQUACO",
            biller_reference="A-1",
        )
        session.commit()

        report = _run(session, service)
        session.commit()

        assert report.differences == []
        assert other.status == PaymentStatus.COMPLETED


def test_settlement_date_can_be_iso_string_and_record_row_numbers_start_at_one(sessions):
    service, _payment_service, _wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        report = _run(
            session,
            service,
            "B-1,PL-1,10.00,SUCCESS,2026-12-18T09:00:00Z",
            "B-2,PL-2,20.00,FAILED,",
            settlement_date="2026-12-18",
        )
        session.flush()
        records = session.scalars(
            select(SettlementRecord)
            .where(SettlementRecord.file_id == report.file_id)
            .order_by(SettlementRecord.row_number)
        ).all()
        assert [record.row_number for record in records] == [1, 2]


def test_completed_payment_from_earlier_day_absent_from_file_is_flagged_only(sessions):
    service, _payment_service, _wallet, _fees, _ = _setup(sessions)
    old_day = NOW - timedelta(days=3)
    with sessions() as session:
        old = _payment(
            session,
            status=PaymentStatus.COMPLETED,
            biller_reference="B-OLD",
            created_at=old_day,
        )
        session.commit()

        report = _run(session, service)
        session.commit()

        assert old.status == PaymentStatus.COMPLETED
        [difference] = report.differences
        assert difference.type is DifferenceType.MISSING_IN_SETTLEMENT
        assert difference.paylink_reference == str(old.reference)


def test_principal_actor_is_recorded_on_report_generation_audit(sessions):
    service, _payment_service, _wallet, _fees, _ = _setup(sessions)
    actor = Principal(uuid4(), "support")
    with sessions() as session:
        report = _run(session, service, actor=actor)
        session.flush()
        audit = session.scalar(
            select(AuditEntry).where(
                AuditEntry.action == "RECONCILIATION_REPORT_GENERATED",
                AuditEntry.object_id == str(report.id),
            )
        )
        assert audit is not None
        assert audit.actor_id == actor.account_id
        assert audit.actor_role == "support"


def test_payment_reference_can_be_uppercase_uuid_in_settlement_file(sessions):
    service, _payment_service, _wallet, _fees, _ = _setup(sessions)
    with sessions() as session:
        reference = uuid4()
        payment = _payment(
            session,
            reference=reference,
            status=PaymentStatus.COMPLETED,
            biller_reference="B-1",
        )
        session.commit()

        report = _run(
            session,
            service,
            f"B-1,{str(reference).upper()},100.00,SUCCESS,2026-12-18T09:00:00Z",
        )
        session.commit()
        assert report.differences == []
        assert payment.status == PaymentStatus.COMPLETED
