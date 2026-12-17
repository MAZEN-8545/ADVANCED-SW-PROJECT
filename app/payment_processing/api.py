"""FastAPI boundary for payment, support and authenticated biller callbacks."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    ValidationError,
)
from starlette.concurrency import run_in_threadpool

from app.biller_integration.base import BillerResult, BillerStatus

from . import records
from .contracts import PaymentError, Principal
from .service import PaymentService
from .state import PaymentStatus

router = APIRouter(prefix="/api", tags=["payments"])
bearer = HTTPBearer(auto_error=False)


def payment_error_handler(_request: Request, error: PaymentError) -> JSONResponse:
    return JSONResponse(status_code=error.status_code, content={"detail": str(error)})


def get_service(request: Request) -> PaymentService:
    service = getattr(request.app.state, "payment_service", None)
    if service is None:
        raise HTTPException(503, "payment modules are not configured")
    return service


Service = Annotated[PaymentService, Depends(get_service)]


def get_principal(
    service: Service,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Principal:
    principal = service.ports.auth.authenticate(credentials.credentials) if credentials else None
    if principal is None:
        raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"})
    return principal


def payer_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role not in {"customer", "agent"}:
        raise HTTPException(403, "payer role required")
    return principal


def support_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role != "support":
        raise HTTPException(403, "support role required")
    return principal


def admin_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role != "admin":
        raise HTTPException(403, "admin role required")
    return principal


Payer = Annotated[Principal, Depends(payer_only)]
Support = Annotated[Principal, Depends(support_only)]
Admin = Annotated[Principal, Depends(admin_only)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Timestamp = Annotated[
    datetime, PlainSerializer(lambda value: value.astimezone(UTC), when_used="json")
]


def parse_amount(value: object) -> Decimal:
    if not isinstance(value, str):
        raise ValueError("amount must be a decimal string")
    try:
        return Decimal(value)
    except InvalidOperation as error:
        raise ValueError("invalid amount") from error


def reject_json_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant: {value}")


class InquiryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service_id: Annotated[str, Field(min_length=1, max_length=100)]
    fields: dict[str, str]
    amount: Annotated[Decimal, BeforeValidator(parse_amount)] | None = None


class InquiryResponse(BaseModel):
    reference: UUID
    amount: Decimal
    fee: Decimal
    total: Decimal
    expires_at: Timestamp


class PayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inquiry_reference: UUID


class PaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    reference: UUID
    inquiry_reference: UUID
    biller_code: str
    biller_reference: str | None
    amount: Decimal
    fee: Decimal
    total: Decimal
    status: PaymentStatus
    reason: str | None
    created_at: Timestamp
    updated_at: Timestamp
    query_attempts: int
    next_query_at: Timestamp | None


class EventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    kind: str
    source: str
    occurred_at: Timestamp
    from_status: PaymentStatus | None
    to_status: PaymentStatus | None
    reason: str | None


class SupportEventResponse(EventResponse):
    details: dict


class RefundBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Reason


class RefundResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    reference: UUID
    reason: str
    requested_at: Timestamp
    approved_at: Timestamp | None
    approved_by: UUID | None
    refunded_amount: Decimal | None


class AuditResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    occurred_at: Timestamp
    actor_id: UUID | None
    actor_role: str
    action: str
    reason: str | None
    details: dict


class SupportResponse(BaseModel):
    payment: PaymentResponse
    payer_id: UUID
    events: list[SupportEventResponse]
    ledger_entries: list[dict]
    notifications: list[dict]
    refund: RefundResponse | None
    audit: list[AuditResponse]


class BillerFailureResponse(BaseModel):
    biller_code: str
    count: int


class DailyTotalsResponse(BaseModel):
    day: date
    timezone: str
    currency: str
    payments_count: int
    payments_value: Decimal
    fees_earned: Decimal
    commissions_paid: Decimal
    failures_by_biller: list[BillerFailureResponse]


class Callback(BaseModel):
    model_config = ConfigDict(extra="ignore")
    paylink_reference: Annotated[str, Field(min_length=1, max_length=200)]
    biller_reference: Annotated[str, Field(min_length=1, max_length=200)]
    status: Literal["SUCCESS", "FAILED"]
    completed_at: datetime | None = None
    error_code: Annotated[str, Field(max_length=200)] | None = None
    message: Reason | None = None


@router.post("/payments/inquiries", response_model=InquiryResponse, status_code=201)
async def inquire(body: InquiryRequest, payer: Payer, service: Service):
    quote = await service.inquire(payer, body.service_id, body.fields, body.amount)
    return InquiryResponse(
        reference=quote.reference,
        amount=quote.amount,
        fee=quote.fee,
        total=quote.amount + quote.fee,
        expires_at=quote.expires_at,
    )


@router.post("/payments", response_model=PaymentResponse)
async def pay(
    body: PayRequest,
    payer: Payer,
    service: Service,
    key: Annotated[
        str,
        Header(alias="Idempotency-Key", min_length=1, max_length=100, pattern=r"^[\x21-\x7e]+$"),
    ],
):
    return await service.confirm(payer, body.inquiry_reference, key)


@router.get("/payments", response_model=list[PaymentResponse])
def history(payer: Payer, service: Service, limit: Limit = 20, offset: Offset = 0):
    return records.payment_history(service, payer, limit, offset)


@router.get("/payments/{reference}", response_model=PaymentResponse)
def details(reference: UUID, payer: Payer, service: Service):
    return records.payment_details(service, payer, reference)


@router.get("/payments/{reference}/events", response_model=list[EventResponse])
def events(reference: UUID, payer: Payer, service: Service, limit: Limit = 20, offset: Offset = 0):
    return records.payment_events(service, payer, reference, limit, offset)


@router.get("/support/payments/{reference}", response_model=SupportResponse)
def support_search(reference: UUID, _staff: Support, service: Service):
    return records.support_details(service, reference)


@router.get("/support/payments/{reference}/audit", response_model=list[AuditResponse])
def support_audit(reference: UUID, _staff: Support, service: Service):
    return records.payment_audit(service, reference)


@router.get("/admin/daily-totals", response_model=DailyTotalsResponse)
def daily_totals(_admin: Admin, service: Service, day: date | None = None):
    return records.daily_totals(service, day)


@router.post("/payments/{reference}/refund-requests", response_model=RefundResponse)
def refund_request(reference: UUID, body: RefundBody, payer: Payer, service: Service):
    return records.request_refund(service, payer, reference, body.reason)


@router.post("/support/payments/{reference}/refund-approval", response_model=RefundResponse)
def refund_approval(reference: UUID, staff: Support, service: Service):
    return records.approve_refund(service, staff, reference)


@router.post("/callbacks/{biller_code}")
async def biller_callback(biller_code: str, request: Request, service: Service):
    """Authenticate, validate and durably apply one biller callback."""
    code = biller_code.upper()
    raw = await request.body()
    if not await service.ports.billers.verify_callback(code, request.headers, raw):
        raise HTTPException(401, "invalid biller callback credentials")
    try:
        callback = Callback.model_validate_json(raw)
        payload = json.loads(raw, parse_constant=reject_json_constant)
    except (ValidationError, ValueError) as error:
        raise HTTPException(422, "invalid callback payload") from error
    result = BillerResult(
        callback.paylink_reference,
        BillerStatus(callback.status),
        callback.biller_reference,
        callback.error_code,
        callback.message,
    )
    outcome = await run_in_threadpool(
        service.process_callback,
        callback.paylink_reference,
        code,
        result,
        payload,
    )
    return {"result": getattr(outcome, "value", outcome)}
