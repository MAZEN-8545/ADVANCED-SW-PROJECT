"""FastAPI boundary for settlement reconciliation and support review (US-31, US-36)."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, PlainSerializer
from sqlalchemy.orm import Session

from app.payment_processing.contracts import AuthPort, Principal
from app.shared.db import get_session

from .errors import (
    DifferenceAlreadyReviewedError,
    DifferenceNotFoundError,
    ReconciliationError,
    ReportNotFoundError,
)
from .models import (
    DifferenceStatus,
    DifferenceType,
    ReconciliationDifference,
    ReconciliationReport,
)
from .service import ReconciliationService

router = APIRouter(prefix="/api/support", tags=["reconciliation"])
bearer = HTTPBearer(auto_error=False)

SessionDep = Annotated[Session, Depends(get_session)]


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


Timestamp = Annotated[datetime, PlainSerializer(_as_utc, when_used="json")]


def reconciliation_error_handler(_request: Request, error: ReconciliationError) -> JSONResponse:
    if isinstance(error, ReportNotFoundError | DifferenceNotFoundError):
        status_code = 404
    elif isinstance(error, DifferenceAlreadyReviewedError):
        status_code = 409
    else:
        status_code = 422
    return JSONResponse(status_code=status_code, content={"detail": str(error)})


def get_auth(request: Request) -> AuthPort:
    auth = getattr(request.app.state, "auth", None)
    if auth is None:
        raise HTTPException(503, "authentication is not configured")
    return auth


def get_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    auth: Annotated[AuthPort, Depends(get_auth)],
) -> Principal:
    principal = auth.authenticate(credentials.credentials) if credentials else None
    if principal is None:
        raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"})
    return principal


def support_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role != "support":
        raise HTTPException(403, "support role required")
    return principal


def get_service(request: Request) -> ReconciliationService:
    service = getattr(request.app.state, "reconciliation_service", None)
    if service is not None:
        return service
    payments = getattr(request.app.state, "payment_service", None)
    if payments is None:
        raise HTTPException(503, "reconciliation module is not configured")
    return ReconciliationService(payments)


Support = Annotated[Principal, Depends(support_only)]
Service = Annotated[ReconciliationService, Depends(get_service)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


class RunReconciliationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    biller_code: str = Field(min_length=1, max_length=100)
    settlement_date: date
    file_name: str = Field(min_length=1, max_length=255)
    csv_text: str = Field(validation_alias=AliasChoices("csv_text", "csv", "content"))
    complete: bool = True
    verified: bool = True


class ReviewDifferenceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(
        min_length=1,
        max_length=1000,
        validation_alias=AliasChoices("note", "resolution_note", "review_note"),
    )


class DifferenceResponse(BaseModel):
    id: UUID
    report_id: UUID
    type: DifferenceType
    payment_reference: str
    paylink_reference: str
    biller_reference: str | None
    our_status: str | None
    biller_status: str | None
    our_amount: Decimal | None
    settlement_amount: Decimal | None
    detail: str
    status: DifferenceStatus
    review_note: str | None
    reviewed_at: Timestamp | None
    reviewed_by: UUID | None


class ReportResponse(BaseModel):
    id: UUID
    file_id: UUID
    biller_code: str
    settlement_date: date
    source_file_name: str
    generated_at: Timestamp
    differences: list[DifferenceResponse]


def _difference_response(difference: ReconciliationDifference) -> DifferenceResponse:
    return DifferenceResponse(
        id=difference.id,
        report_id=difference.report_id,
        type=difference.kind,
        payment_reference=difference.paylink_reference,
        paylink_reference=difference.paylink_reference,
        biller_reference=difference.biller_reference,
        our_status=difference.our_status,
        biller_status=difference.biller_status,
        our_amount=difference.our_amount,
        settlement_amount=difference.settlement_amount,
        detail=difference.detail,
        status=difference.status,
        review_note=difference.review_note,
        reviewed_at=difference.reviewed_at,
        reviewed_by=difference.reviewed_by,
    )


def _report_response(report: ReconciliationReport) -> ReportResponse:
    differences = sorted(
        report.differences,
        key=lambda item: (item.paylink_reference, item.kind.value),
    )
    return ReportResponse(
        id=report.id,
        file_id=report.file_id,
        biller_code=report.biller_code,
        settlement_date=report.settlement_date,
        source_file_name=report.source_file_name,
        generated_at=report.generated_at,
        differences=[_difference_response(item) for item in differences],
    )


@router.post("/reconciliation/reports", response_model=ReportResponse, status_code=201)
def run_reconciliation(
    body: RunReconciliationRequest,
    staff: Support,
    service: Service,
    session: SessionDep,
):
    report = service.reconcile(
        session,
        biller_code=body.biller_code,
        settlement_date=body.settlement_date,
        file_name=body.file_name,
        csv_text=body.csv_text,
        complete=body.complete,
        verified=body.verified,
        actor=staff,
    )
    session.commit()
    return _report_response(report)


@router.get("/reconciliation/reports", response_model=list[ReportResponse])
def list_reconciliation_reports(
    _staff: Support,
    service: Service,
    session: SessionDep,
    limit: Limit = 20,
    offset: Offset = 0,
):
    return [
        _report_response(report)
        for report in service.list_reports(session, limit=limit, offset=offset)
    ]


@router.get("/reconciliation/reports/{report_id}", response_model=ReportResponse)
def get_reconciliation_report(
    report_id: UUID,
    _staff: Support,
    service: Service,
    session: SessionDep,
):
    return _report_response(service.get_report(session, report_id))


@router.get(
    "/reconciliation/differences/{difference_id}",
    response_model=DifferenceResponse,
)
def get_reconciliation_difference(
    difference_id: UUID,
    _staff: Support,
    service: Service,
    session: SessionDep,
):
    return _difference_response(service.get_difference(session, difference_id))


@router.post(
    "/reconciliation/differences/{difference_id}/review",
    response_model=DifferenceResponse,
)
def review_reconciliation_difference(
    difference_id: UUID,
    body: ReviewDifferenceRequest,
    staff: Support,
    service: Service,
    session: SessionDep,
):
    difference = service.review_difference(
        session,
        difference_id,
        note=body.note,
        reviewer=staff,
    )
    session.commit()
    return _difference_response(difference)
