"""Settlement-file reconciliation and support review (US-31, US-36, FR-26).

Transaction contract: every method operates on the caller's ``Session`` and never
commits or rolls back. A settlement upload and its report commit atomically with
any payment update and its audit rows. Reviewing a flagged difference only closes
the difference; it never mutates the payment.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.biller_integration.base import BillerResult, BillerStatus
from app.biller_integration.config import load_config
from app.payment_processing.contracts import Principal
from app.payment_processing.models import Payment
from app.payment_processing.service import PaymentService, utc_now
from app.payment_processing.state import PaymentStatus
from app.shared.audit import record_audit

from .compare import Discrepancy, DiscrepancyKind, PaymentRecord, compare
from .errors import (
    DifferenceAlreadyReviewedError,
    DifferenceNotFoundError,
    InvalidReviewNoteError,
    InvalidSettlementError,
    InvalidSettlementFileError,
    ReportNotFoundError,
    UnknownBillerError,
)
from .models import (
    DifferenceStatus,
    DifferenceType,
    ReconciliationDifference,
    ReconciliationReport,
    SettlementFile,
    SettlementFileStatus,
    SettlementRecord,
)
from .parser import SettlementFormatError, SettlementRow, parse_settlement_csv

S = PaymentStatus
_KIND_TO_TYPE = {
    DiscrepancyKind.STATUS_MISMATCH: DifferenceType.STATUS_MISMATCH,
    DiscrepancyKind.AMOUNT_MISMATCH: DifferenceType.AMOUNT_MISMATCH,
    DiscrepancyKind.MISSING_AT_BILLER: DifferenceType.MISSING_IN_SETTLEMENT,
    DiscrepancyKind.MISSING_IN_PAYLINK: DifferenceType.MISSING_IN_PAYLINK,
    DiscrepancyKind.DUPLICATE_IN_FILE: DifferenceType.DUPLICATE_IN_FILE,
    DiscrepancyKind.REFERENCE_MISMATCH: DifferenceType.REFERENCE_MISMATCH,
}
_MAX_NOTE_LENGTH = 1000
_AUDIT_REASON_LENGTH = 200


@lru_cache(maxsize=1)
def _configured_billers() -> frozenset[str]:
    """Biller codes configured for the platform settlement adapters."""
    try:
        config = load_config()
        billers = config.get("billers", {})
        if isinstance(billers, dict):
            return frozenset(str(code).upper() for code in billers)
    except Exception:  # pragma: no cover - a missing file is reported as an unknown biller
        pass
    return frozenset()


def _normalize_biller_code(value: object) -> str:
    if not isinstance(value, str):
        raise InvalidSettlementError("biller code is required")
    code = value.strip().upper()
    if not code or len(code) > 100:
        raise InvalidSettlementError("biller code must be 1 to 100 characters")
    return code


def _normalize_date(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as error:
            raise InvalidSettlementError("settlement date must be YYYY-MM-DD") from error
    raise InvalidSettlementError("settlement date is required")


def _normalize_file_name(value: object) -> str:
    if not isinstance(value, str):
        raise InvalidSettlementError("file name is required")
    name = value.strip()
    if not name or len(name) > 255:
        raise InvalidSettlementError("file name must be 1 to 255 characters")
    return name


def _choose_payment(
    row: SettlementRow,
    bills: list[Payment],
    by_uuid: dict[UUID, Payment],
) -> Payment | None:
    """Match by PayLink reference first, then by biller reference and amount (A23)."""
    try:
        reference = UUID(row.paylink_reference)
    except (ValueError, AttributeError):
        reference = None
    if reference is not None and (payment := by_uuid.get(reference)) is not None:
        return payment

    # A settlement file may show a biller/display reference rather than PayLink's UUID.
    # Prefer an unambiguous biller-reference + amount match (A23), then a unique
    # biller reference so that an amount discrepancy is reported as AMOUNT_MISMATCH.
    if not row.biller_reference:
        return None
    by_biller = [p for p in bills if p.biller_reference == row.biller_reference]
    if not by_biller:
        return None
    exact = [p for p in by_biller if Decimal(p.amount) == row.amount]
    if len(exact) == 1:
        return exact[0]
    if not exact and len(by_biller) == 1:
        return by_biller[0]
    return None


@dataclass
class _RowMatch:
    row: SettlementRow
    payment: Payment | None
    canonical_reference: str
    row_number: int


class ReconciliationService:
    """Run nightly comparisons and let support close flagged differences."""

    def __init__(
        self,
        payments: PaymentService | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
        known_billers: frozenset[str] | None = None,
    ) -> None:
        self.payments = payments
        self.clock = clock or getattr(payments, "clock", None) or utc_now
        self._known_billers = (
            frozenset(code.upper() for code in known_billers)
            if known_billers is not None
            else None
        )

    # ------------------------------------------------------------------ report run
    def reconcile(
        self,
        session: Session,
        *,
        biller_code: str,
        settlement_date: date | str,
        file_name: str,
        csv_text: str,
        complete: bool = True,
        verified: bool = True,
        actor: Principal | None = None,
    ) -> ReconciliationReport:
        """Import one settlement file, apply safe resolutions, and persist its report.

        ``complete=False`` or ``verified=False`` protects against acting on a
        missing row: absent completed payments are not flagged and absent
        ``Unknown`` payments are not failed/refunded. An unverified file also
        never submits settlement evidence that changes a payment.
        """
        if not isinstance(complete, bool) or not isinstance(verified, bool):
            raise InvalidSettlementError("complete and verified must be booleans")
        code = _normalize_biller_code(biller_code)
        day = _normalize_date(settlement_date)
        name = _normalize_file_name(file_name)
        if not isinstance(csv_text, str):
            raise InvalidSettlementError("settlement CSV text is required")
        self._validate_biller(session, code)

        try:
            rows = parse_settlement_csv(csv_text)
        except SettlementFormatError as error:
            raise InvalidSettlementFileError(str(error), error.line_number) from error
        for index, row in enumerate(rows, start=1):
            if not isinstance(row.amount, Decimal) or row.amount <= 0:
                raise InvalidSettlementFileError(
                    f"data row {index}: amount must be positive", index + 1
                )

        bills = list(
            session.scalars(
                select(Payment)
                .where(Payment.biller_code == code)
                .order_by(Payment.created_at, Payment.reference)
            ).all()
        )
        by_uuid = {payment.reference: payment for payment in bills}
        matches: list[_RowMatch] = []
        for index, row in enumerate(rows, start=1):
            payment = _choose_payment(row, bills, by_uuid)
            canonical = str(payment.reference) if payment is not None else row.paylink_reference
            matches.append(
                _RowMatch(
                    row=row,
                    payment=payment,
                    canonical_reference=canonical,
                    row_number=index,
                )
            )

        # duplicate canonical references must be flagged and never auto-resolved
        reference_counts = Counter(item.canonical_reference for item in matches)
        duplicate_references = {
            reference for reference, count in reference_counts.items() if count > 1
        }
        first_by_reference = {}
        for item in matches:
            first_by_reference.setdefault(item.canonical_reference, item)

        outcome_by_reference: dict[str, str] = {}
        now = self.clock()
        settlement_file = SettlementFile(
            id=uuid4(),
            biller_code=code,
            settlement_date=day,
            file_name=name,
            received_at=now,
            status=SettlementFileStatus.PROCESSED,
        )
        session.add(settlement_file)

        # Resolve listed Unknown payments only with complete, verified row evidence.
        if verified:
            for reference, item in first_by_reference.items():
                payment = item.payment
                if payment is None or payment.status != S.UNKNOWN:
                    continue
                if reference in duplicate_references:
                    outcome_by_reference[reference] = "DUPLICATE"
                    continue
                conflict = self._conflict(payment, item.row)
                if conflict:
                    outcome_by_reference[reference] = "FLAGGED"
                    continue
                outcome = self._apply_row_evidence(
                    session,
                    payment=payment,
                    biller_code=code,
                    row=item.row,
                    source="reconciliation",
                )
                if outcome is not None:
                    outcome_by_reference[reference] = outcome

        # An absent Unknown payment is a refusal only in a complete verified file.
        listed_references = set(first_by_reference)
        if complete and verified:
            for payment in bills:
                reference = str(payment.reference)
                if reference in listed_references:
                    continue
                if payment.status == S.UNKNOWN:
                    outcome = self._apply_missing_unknown(
                        session, payment=payment, biller_code=code
                    )
                    if outcome is not None:
                        outcome_by_reference[reference] = outcome

        payments_for_compare = [
            PaymentRecord(
                paylink_reference=str(payment.reference),
                status=payment.status.value,
                amount=Decimal(payment.amount),
            )
            for payment in bills
        ]
        normalized_rows = [
            replace(item.row, paylink_reference=item.canonical_reference) for item in matches
        ]
        discrepancies = compare(payments_for_compare, normalized_rows)
        if not (complete and verified):
            discrepancies = [
                discrepancy
                for discrepancy in discrepancies
                if discrepancy.kind is not DiscrepancyKind.MISSING_AT_BILLER
            ]
        discrepancies.extend(self._reference_mismatches(matches, duplicate_references))
        discrepancies.extend(
            self._amount_mismatches(discrepancies, matches, duplicate_references)
        )

        report = ReconciliationReport(
            id=uuid4(),
            file_id=settlement_file.id,
            biller_code=code,
            settlement_date=day,
            source_file_name=name,
            generated_at=now,
        )
        session.add(report)

        for item in matches:
            outcome = outcome_by_reference.get(item.canonical_reference)
            if outcome is None:
                if item.payment is None:
                    outcome = "UNMATCHED"
                elif item.canonical_reference in duplicate_references:
                    outcome = "DUPLICATE"
                else:
                    outcome = "MATCHED"
            settlement_file.records.append(
                SettlementRecord(
                    id=uuid4(),
                    file_id=settlement_file.id,
                    row_number=item.row_number,
                    biller_reference=item.row.biller_reference,
                    paylink_reference=item.row.paylink_reference,
                    amount=item.row.amount,
                    biller_status=item.row.status,
                    paid_at=item.row.paid_at,
                    matched_payment_id=(
                        item.payment.reference if item.payment is not None else None
                    ),
                    result=outcome,
                )
            )

        payments_by_reference = {str(payment.reference): payment for payment in bills}
        for discrepancy in discrepancies:
            item = first_by_reference.get(discrepancy.paylink_reference)
            payment = payments_by_reference.get(discrepancy.paylink_reference)
            biller_reference = None
            if item is not None and item.row.biller_reference:
                biller_reference = item.row.biller_reference
            elif payment is not None:
                biller_reference = payment.biller_reference
            difference = ReconciliationDifference(
                id=uuid4(),
                report_id=report.id,
                kind=_KIND_TO_TYPE[discrepancy.kind],
                paylink_reference=discrepancy.paylink_reference,
                biller_reference=biller_reference,
                our_status=discrepancy.our_status,
                biller_status=discrepancy.biller_status,
                our_amount=discrepancy.our_amount,
                settlement_amount=discrepancy.biller_amount,
                detail=discrepancy.detail,
                status=DifferenceStatus.OPEN,
            )
            report.differences.append(difference)
        report.differences.sort(
            key=lambda item: (item.paylink_reference, item.kind.value)
        )

        record_audit(
            session,
            actor_id=actor.account_id if actor else None,
            actor_role=actor.role if actor else "system",
            action="RECONCILIATION_REPORT_GENERATED",
            reason=f"{code} settlement {day.isoformat()}"[:200],
            object_type="reconciliation_report",
            object_id=report.id,
            details={
                "biller_code": code,
                "settlement_date": day.isoformat(),
                "source_file_name": name,
                "file_name": name,
                "records": len(rows),
                "differences": len(report.differences),
                "complete": complete,
                "verified": verified,
            },
            occurred_at=now,
        )
        session.flush()
        return report

    # ------------------------------------------------------------------ support reads
    def get_report(self, session: Session, report_id: UUID) -> ReconciliationReport:
        report = session.scalar(
            select(ReconciliationReport)
            .where(ReconciliationReport.id == report_id)
            .options(selectinload(ReconciliationReport.differences))
        )
        if report is None:
            raise ReportNotFoundError("reconciliation report not found")
        report.differences = sorted(
            report.differences,
            key=lambda item: (item.paylink_reference, item.kind.value),
        )
        return report

    def list_reports(
        self, session: Session, *, limit: int = 20, offset: int = 0
    ) -> list[ReconciliationReport]:
        reports = list(
            session.scalars(
                select(ReconciliationReport)
                .options(selectinload(ReconciliationReport.differences))
                .order_by(
                    ReconciliationReport.settlement_date.desc(),
                    ReconciliationReport.generated_at.desc(),
                    ReconciliationReport.id.desc(),
                )
                .limit(limit)
                .offset(offset)
            ).all()
        )
        for report in reports:
            report.differences = sorted(
                report.differences,
                key=lambda item: (item.paylink_reference, item.kind.value),
            )
        return reports

    def get_difference(
        self, session: Session, difference_id: UUID
    ) -> ReconciliationDifference:
        difference = session.get(ReconciliationDifference, difference_id)
        if difference is None:
            raise DifferenceNotFoundError("reconciliation difference not found")
        return difference

    # ------------------------------------------------------------------ US-36 review
    def review_difference(
        self,
        session: Session,
        difference_id: UUID,
        note: str,
        reviewer: Principal,
    ) -> ReconciliationDifference:
        """Close one flagged difference with a note and reviewer; payment stays untouched."""
        if not isinstance(note, str):
            raise InvalidReviewNoteError("a resolution note is required")
        cleaned = note.strip()
        if not cleaned:
            raise InvalidReviewNoteError("a resolution note is required")
        if len(cleaned) > _MAX_NOTE_LENGTH:
            raise InvalidReviewNoteError(
                f"resolution note must be at most {_MAX_NOTE_LENGTH} characters"
            )
        difference = session.get(ReconciliationDifference, difference_id, with_for_update=True)
        if difference is None:
            raise DifferenceNotFoundError("reconciliation difference not found")
        if difference.status == DifferenceStatus.REVIEWED:
            raise DifferenceAlreadyReviewedError("difference has already been reviewed")

        reviewed_at = self.clock()
        difference.status = DifferenceStatus.REVIEWED
        difference.review_note = cleaned
        difference.reviewed_at = reviewed_at
        difference.reviewed_by = reviewer.account_id
        record_audit(
            session,
            actor_id=reviewer.account_id,
            actor_role=reviewer.role,
            action="RECONCILIATION_DIFFERENCE_REVIEWED",
            reason=cleaned[:_AUDIT_REASON_LENGTH],
            object_type="reconciliation_difference",
            object_id=difference.id,
            details={
                "report_id": str(difference.report_id),
                "payment_reference": difference.paylink_reference,
                "type": difference.kind.value,
                "note": cleaned,
                "status": DifferenceStatus.REVIEWED.value,
            },
            occurred_at=reviewed_at,
        )
        session.flush()
        return difference

    # ------------------------------------------------------------------ helpers
    def _validate_biller(self, session: Session, code: str) -> None:
        if self._known_billers is not None:
            known = self._known_billers
        else:
            known = _configured_billers()
        if code in known:
            return
        existing = session.scalar(
            select(Payment.reference).where(Payment.biller_code == code).limit(1)
        )
        if existing is not None:
            return
        raise UnknownBillerError(f"unknown biller: {code}")

    @staticmethod
    def _conflict(payment: Payment, row: SettlementRow) -> str | None:
        if Decimal(payment.amount) != row.amount:
            return "amount mismatch"
        if (
            payment.biller_reference
            and row.biller_reference
            and payment.biller_reference != row.biller_reference
        ):
            return "biller reference mismatch"
        return None

    def _require_payment_service(self) -> PaymentService:
        if self.payments is None:
            raise InvalidSettlementError(
                "a PaymentService is required to apply settlement results"
            )
        return self.payments

    def _apply_row_evidence(
        self,
        session: Session,
        *,
        payment: Payment,
        biller_code: str,
        row: SettlementRow,
        source: str,
    ) -> str | None:
        service = self._require_payment_service()
        locked = session.get(
            Payment,
            payment.reference,
            with_for_update=True,
            populate_existing=True,
        )
        if locked is None or locked.status != S.UNKNOWN:
            return None
        if locked.biller_code != biller_code:
            return None
        if self._conflict(locked, row):
            return None
        status = BillerStatus.SUCCESS if row.status == "SUCCESS" else BillerStatus.FAILED
        result = BillerResult(
            payment_ref=str(locked.reference),
            status=status,
            biller_ref=row.biller_reference or None,
            reason=(
                "settlement confirmed payment"
                if status == BillerStatus.SUCCESS
                else "settlement reported failed payment"
            ),
        )
        service.apply_result(session, locked, biller_code, result, source)
        return "AUTO_COMPLETED" if status == BillerStatus.SUCCESS else "AUTO_REFUNDED"

    def _apply_missing_unknown(
        self,
        session: Session,
        *,
        payment: Payment,
        biller_code: str,
    ) -> str | None:
        service = self._require_payment_service()
        locked = session.get(
            Payment,
            payment.reference,
            with_for_update=True,
            populate_existing=True,
        )
        if locked is None or locked.status != S.UNKNOWN:
            return None
        if locked.biller_code != biller_code:
            return None
        result = BillerResult(
            payment_ref=str(locked.reference),
            status=BillerStatus.FAILED,
            reason="absent from verified settlement file",
        )
        service.apply_result(session, locked, biller_code, result, "reconciliation")
        return "AUTO_REFUNDED"

    @staticmethod
    def _amount_mismatches(
        discrepancies: list[Discrepancy],
        matches: list[_RowMatch],
        duplicate_references: set[str],
    ) -> list[Discrepancy]:
        reported = {
            (item.paylink_reference, item.kind) for item in discrepancies
        }
        extra = []
        seen = set()
        for item in matches:
            reference = item.canonical_reference
            payment = item.payment
            if (
                payment is None
                or reference in duplicate_references
                or reference in seen
                or Decimal(payment.amount) == item.row.amount
                or (reference, DiscrepancyKind.AMOUNT_MISMATCH) in reported
            ):
                continue
            seen.add(reference)
            extra.append(
                Discrepancy(
                    paylink_reference=reference,
                    kind=DiscrepancyKind.AMOUNT_MISMATCH,
                    our_status=payment.status.value,
                    biller_status=item.row.status,
                    our_amount=Decimal(payment.amount),
                    biller_amount=item.row.amount,
                    detail=(
                        f"PayLink {Decimal(payment.amount)} differs from biller {item.row.amount}"
                    ),
                )
            )
        return extra

    @staticmethod
    def _reference_mismatches(
        matches: list[_RowMatch],
        duplicate_references: set[str],
    ) -> list[Discrepancy]:
        mismatches = []
        seen = set()
        for item in matches:
            if item.canonical_reference in duplicate_references:
                continue
            payment = item.payment
            if payment is None or item.canonical_reference in seen:
                continue
            if (
                payment.biller_reference
                and item.row.biller_reference
                and payment.biller_reference != item.row.biller_reference
            ):
                seen.add(item.canonical_reference)
                mismatches.append(
                    Discrepancy(
                        paylink_reference=item.canonical_reference,
                        kind=DiscrepancyKind.REFERENCE_MISMATCH,
                        our_status=payment.status.value,
                        biller_status=item.row.status,
                        our_amount=Decimal(payment.amount),
                        biller_amount=item.row.amount,
                        detail=(
                            f"PayLink biller reference {payment.biller_reference!r} "
                            f"differs from settlement {item.row.biller_reference!r}"
                        ),
                    )
                )
        return mismatches
