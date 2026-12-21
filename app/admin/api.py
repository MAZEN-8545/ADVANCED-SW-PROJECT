"""Read APIs for the separate Admin Portal.

Every route requires a signed token whose role is ``admin``. Existing catalog, fee,
limit, account block/unblock and agent-creation writes stay on their original routes,
which already enforce the same role. Support/refund approval remains support-only on
``/api/support/*``; admins can read refund state here but cannot approve it.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session

from app.accounts_wallet.models import (
    Account,
    AccountKind,
    AccountStatus,
    LedgerEntry,
    Wallet,
)
from app.biller_catalog.models import Biller, BillerService, ServiceInputField
from app.biller_integration.factory import is_biller_supported
from app.fees_commissions.repository import FeeConfigRepository
from app.payment_processing import records
from app.payment_processing.api import DailyTotalsResponse, SupportResponse
from app.payment_processing.api import get_service as get_payment_service
from app.payment_processing.models import Payment, RefundRequest
from app.payment_processing.service import PaymentService
from app.payment_processing.state import PaymentStatus
from app.shared.audit import AuditEntry
from app.shared.auth import Admin, Support
from app.shared.db import get_session

from .schemas import (
    AdminAgent,
    AdminAgentPage,
    AdminAuditItem,
    AdminAuditPage,
    AdminCatalogBiller,
    AdminCatalogField,
    AdminCatalogResponse,
    AdminCatalogService,
    AdminCustomer,
    AdminCustomerPage,
    AdminOverview,
    AdminPaymentItem,
    AdminPaymentPage,
    AdminRefundItem,
    AdminRefundPage,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])
support_router = APIRouter(prefix="/api/support", tags=["support"])
SessionDep = Annotated[Session, Depends(get_session)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
Search = Annotated[str | None, Query(max_length=120)]


def _money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))


def _search_pattern(term: str | None) -> str | None:
    normalized = (term or "").strip()
    return f"%{normalized}%" if normalized else None


def _effective_status(account: Account) -> AccountStatus:
    if account.is_blocked_at(datetime.now(UTC)):
        return AccountStatus.BLOCKED
    return AccountStatus.ACTIVE


def _normalized_until(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.astimezone(UTC) if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _balances(session: Session, account_ids: list[UUID]) -> dict[UUID, tuple[Decimal, Decimal]]:
    if not account_ids:
        return {}
    wallet_rows = session.execute(
        select(Wallet.account_id, Wallet.id).where(Wallet.account_id.in_(account_ids))
    ).all()
    if not wallet_rows:
        return {}
    by_wallet = {wallet_id: account_id for account_id, wallet_id in wallet_rows}
    sums = session.execute(
        select(
            LedgerEntry.wallet_id,
            func.coalesce(func.sum(LedgerEntry.available_delta), 0),
            func.coalesce(func.sum(LedgerEntry.held_delta), 0),
        )
        .where(LedgerEntry.wallet_id.in_(list(by_wallet)))
        .group_by(LedgerEntry.wallet_id)
    ).all()
    result: dict[UUID, tuple[Decimal, Decimal]] = {}
    for wallet_id, available, held in sums:
        result[by_wallet[wallet_id]] = (_money(available), _money(held))
    return result


def _account_fields(account: Account, balances: tuple[Decimal, Decimal]) -> dict:
    return {
        "id": account.id,
        "kind": account.kind,
        "display_name": account.display_name,
        "phone_number": account.phone_number,
        "email": account.email,
        "status": _effective_status(account),
        "block_reason": account.block_reason,
        "blocked_until": _normalized_until(account.blocked_until),
        "verification_level": account.verification_level,
        "wallet_available": balances[0],
        "wallet_held": balances[1],
    }


def _account_page(
    session: Session,
    *,
    kind: AccountKind,
    search: str | None,
    status: AccountStatus | None,
    limit: int,
    offset: int,
    agents: bool,
):
    filters = [Account.kind == kind]
    if status is not None:
        filters.append(Account.status == status)
    pattern = _search_pattern(search)
    if pattern is not None:
        filters.append(
            or_(
                Account.display_name.ilike(pattern),
                Account.phone_number.ilike(pattern),
                Account.email.ilike(pattern),
                Account.id.cast(String).ilike(pattern),
            )
        )

    total = session.scalar(select(func.count()).select_from(Account).where(*filters)) or 0
    accounts = list(
        session.scalars(
            select(Account)
            .where(*filters)
            .order_by(Account.display_name, Account.id)
            .limit(limit)
            .offset(offset)
        ).all()
    )
    balances = _balances(session, [account.id for account in accounts])
    zero = (Decimal("0.00"), Decimal("0.00"))
    if agents:
        items = [
            AdminAgent(
                **_account_fields(account, balances.get(account.id, zero)),
                terminal_code=account.terminal_code,
                shop_name=account.shop_name,
                shop_address=account.shop_address,
            )
            for account in accounts
        ]
        return AdminAgentPage(items=items, total=int(total), limit=limit, offset=offset)
    items = [
        AdminCustomer(**_account_fields(account, balances.get(account.id, zero)))
        for account in accounts
    ]
    return AdminCustomerPage(items=items, total=int(total), limit=limit, offset=offset)


@router.get("/overview", response_model=AdminOverview)
def overview(_admin: Admin, session: SessionDep):
    """All-time totals grounded in the existing accounts and payment tables."""
    total_customers = (
        session.scalar(
            select(func.count()).select_from(Account).where(Account.kind == AccountKind.CUSTOMER)
        )
        or 0
    )
    total_agents = (
        session.scalar(
            select(func.count()).select_from(Account).where(Account.kind == AccountKind.AGENT)
        )
        or 0
    )
    status_counts = {
        status: int(count)
        for status, count in session.execute(
            select(Payment.status, func.count()).group_by(Payment.status)
        ).all()
    }
    total_payments = sum(status_counts.values())
    successful = status_counts.get(PaymentStatus.COMPLETED, 0)
    failed = status_counts.get(PaymentStatus.FAILED, 0) + status_counts.get(
        PaymentStatus.REJECTED, 0
    )
    refunded = status_counts.get(PaymentStatus.REFUNDED, 0)
    pending = max(0, total_payments - successful - failed - refunded)

    value = session.scalar(
        select(func.coalesce(func.sum(Payment.amount), 0)).where(
            Payment.status == PaymentStatus.COMPLETED
        )
    )
    fee = session.scalar(
        select(func.coalesce(func.sum(Payment.fee), 0)).where(
            Payment.status == PaymentStatus.COMPLETED
        )
    )
    commission = session.scalar(
        select(func.coalesce(func.sum(Payment.commission), 0)).where(
            Payment.status == PaymentStatus.COMPLETED
        )
    )
    reversed_fee = session.scalar(
        select(func.coalesce(func.sum(Payment.fee), 0))
        .join(RefundRequest, RefundRequest.reference == Payment.reference)
        .where(RefundRequest.approved_at.is_not(None))
    )
    reversed_commission = session.scalar(
        select(func.coalesce(func.sum(Payment.commission), 0))
        .join(RefundRequest, RefundRequest.reference == Payment.reference)
        .where(RefundRequest.approved_at.is_not(None))
    )
    refunds_pending = (
        session.scalar(
            select(func.count())
            .select_from(RefundRequest)
            .where(RefundRequest.approved_at.is_(None))
        )
        or 0
    )
    refunds_approved = (
        session.scalar(
            select(func.count())
            .select_from(RefundRequest)
            .where(RefundRequest.approved_at.is_not(None))
        )
        or 0
    )

    return AdminOverview(
        total_customers=int(total_customers),
        total_agents=int(total_agents),
        total_payments=total_payments,
        successful_payments=successful,
        failed_payments=failed,
        refunded_payments=refunded,
        pending_payments=pending,
        refunds_pending=int(refunds_pending),
        refunds_approved=int(refunds_approved),
        total_transaction_value=_money(value),
        fees_earned=_money(fee) - _money(reversed_fee),
        commissions_paid=_money(commission) - _money(reversed_commission),
    )


@router.get("/stats/daily", response_model=list[DailyTotalsResponse])
def daily_stats(
    _admin: Admin,
    service: Annotated[PaymentService, Depends(get_payment_service)],
    days: Annotated[int, Query(ge=1, le=31)] = 7,
):
    """Return one business-day totals row per day, oldest first."""
    zone = ZoneInfo(service.rules.timezone)
    today = service.clock().astimezone(zone).date()
    return [
        records.daily_totals(service, today - timedelta(days=offset))
        for offset in range(days - 1, -1, -1)
    ]


@router.get("/customers", response_model=AdminCustomerPage)
def list_customers(
    _admin: Admin,
    session: SessionDep,
    search: Search = None,
    status: AccountStatus | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
):
    return _account_page(
        session,
        kind=AccountKind.CUSTOMER,
        search=search,
        status=status,
        limit=limit,
        offset=offset,
        agents=False,
    )


@router.get("/agents", response_model=AdminAgentPage)
def list_agents(
    _admin: Admin,
    session: SessionDep,
    search: Search = None,
    status: AccountStatus | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
):
    return _account_page(
        session,
        kind=AccountKind.AGENT,
        search=search,
        status=status,
        limit=limit,
        offset=offset,
        agents=True,
    )


def _payment_filters(
    *,
    search: str | None,
    status: PaymentStatus | None,
    biller_code: str | None,
    date_from: date | None,
    date_to: date | None,
) -> list:
    filters = []
    if status is not None:
        filters.append(Payment.status == status)
    if biller_code:
        filters.append(Payment.biller_code == biller_code.strip().upper())
    if date_from is not None:
        filters.append(Payment.created_at >= datetime.combine(date_from, time.min, tzinfo=UTC))
    if date_to is not None:
        filters.append(
            Payment.created_at < datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=UTC)
        )
    pattern = _search_pattern(search)
    if pattern is not None:
        filters.append(
            or_(
                cast(Payment.reference, String).ilike(pattern),
                cast(Payment.inquiry_reference, String).ilike(pattern),
                Payment.biller_code.ilike(pattern),
                Payment.biller_reference.ilike(pattern),
                Account.display_name.ilike(pattern),
                Account.phone_number.ilike(pattern),
            )
        )
    return filters


@router.get("/payments", response_model=AdminPaymentPage)
def list_payments(
    _admin: Admin,
    session: SessionDep,
    search: Search = None,
    status: PaymentStatus | None = None,
    biller_code: Search = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
):
    filters = _payment_filters(
        search=search,
        status=status,
        biller_code=biller_code,
        date_from=date_from,
        date_to=date_to,
    )
    base = (
        select(Payment, Account, RefundRequest)
        .outerjoin(Account, Account.id == Payment.payer_id)
        .outerjoin(RefundRequest, RefundRequest.reference == Payment.reference)
        .where(*filters)
    )
    total = (
        session.scalar(
            select(func.count())
            .select_from(Payment)
            .outerjoin(Account, Account.id == Payment.payer_id)
            .outerjoin(RefundRequest, RefundRequest.reference == Payment.reference)
            .where(*filters)
        )
        or 0
    )
    rows = session.execute(
        base.order_by(Payment.created_at.desc(), Payment.reference.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    items = [
        AdminPaymentItem(
            reference=payment.reference,
            inquiry_reference=payment.inquiry_reference,
            biller_code=payment.biller_code,
            biller_reference=payment.biller_reference,
            amount=payment.amount,
            fee=payment.fee,
            total=payment.amount + payment.fee,
            status=payment.status,
            reason=payment.reason,
            created_at=payment.created_at,
            updated_at=payment.updated_at,
            query_attempts=payment.query_attempts,
            next_query_at=payment.next_query_at,
            payer_id=payment.payer_id,
            payer_name=account.display_name if account else None,
            payer_phone=account.phone_number if account else None,
            refund_requested=refund is not None,
            refund_approved=bool(refund and refund.approved_at is not None),
        )
        for payment, account, refund in rows
    ]
    return AdminPaymentPage(items=items, total=int(total), limit=limit, offset=offset)


@router.get("/payments/{reference}", response_model=SupportResponse)
def payment_details(
    reference: UUID,
    _admin: Admin,
    service: Annotated[PaymentService, Depends(get_payment_service)],
):
    """Full payment, ledger, notification, refund and audit detail for admins."""
    detail = records.support_details(service, reference)
    with service.sessions() as session:
        account = session.get(Account, detail["payer_id"])
        detail["payer_name"] = account.display_name if account else None
        detail["payer_phone"] = account.phone_number if account else None
    return detail


def _refund_page(
    session: Session,
    *,
    search: str | None,
    status: Literal["pending", "approved", "all"],
    limit: int,
    offset: int,
) -> AdminRefundPage:
    filters = []
    if status == "pending":
        filters.append(RefundRequest.approved_at.is_(None))
    elif status == "approved":
        filters.append(RefundRequest.approved_at.is_not(None))
    pattern = _search_pattern(search)
    if pattern is not None:
        filters.append(
            or_(
                cast(RefundRequest.reference, String).ilike(pattern),
                RefundRequest.reason.ilike(pattern),
                Payment.biller_code.ilike(pattern),
                Account.display_name.ilike(pattern),
                Account.phone_number.ilike(pattern),
            )
        )
    total = (
        session.scalar(
            select(func.count())
            .select_from(RefundRequest)
            .join(Payment, Payment.reference == RefundRequest.reference)
            .outerjoin(Account, Account.id == Payment.payer_id)
            .where(*filters)
        )
        or 0
    )
    rows = session.execute(
        select(RefundRequest, Payment, Account)
        .join(Payment, Payment.reference == RefundRequest.reference)
        .outerjoin(Account, Account.id == Payment.payer_id)
        .where(*filters)
        .order_by(RefundRequest.requested_at.desc(), RefundRequest.reference.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    items = [
        AdminRefundItem(
            reference=refund.reference,
            reason=refund.reason,
            requested_at=refund.requested_at,
            approved_at=refund.approved_at,
            approved_by=refund.approved_by,
            refunded_amount=refund.refunded_amount,
            payment_total=payment.amount + payment.fee,
            payment_status=payment.status,
            biller_code=payment.biller_code,
            payer_id=payment.payer_id,
            payer_name=account.display_name if account else None,
            payer_phone=account.phone_number if account else None,
        )
        for refund, payment, account in rows
    ]
    return AdminRefundPage(items=items, total=int(total), limit=limit, offset=offset)


@router.get("/refunds", response_model=AdminRefundPage)
def list_refunds(
    _admin: Admin,
    session: SessionDep,
    search: Search = None,
    status: Literal["pending", "approved", "all"] = "all",
    limit: Limit = 20,
    offset: Offset = 0,
):
    return _refund_page(session, search=search, status=status, limit=limit, offset=offset)


@support_router.get("/refunds", response_model=AdminRefundPage)
def support_list_refunds(
    _staff: Support,
    session: SessionDep,
    search: Search = None,
    status: Literal["pending", "approved", "all"] = "all",
    limit: Limit = 20,
    offset: Offset = 0,
):
    """Support-only refund queue feeding the existing support approval routes."""
    return _refund_page(session, search=search, status=status, limit=limit, offset=offset)


@router.get("/audit", response_model=AdminAuditPage)
def list_audit(
    _admin: Admin,
    session: SessionDep,
    search: Search = None,
    action: Search = None,
    actor_role: Search = None,
    object_type: Search = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
):
    filters = []
    pattern = _search_pattern(search)
    if pattern is not None:
        filters.append(
            or_(
                AuditEntry.action.ilike(pattern),
                AuditEntry.reason.ilike(pattern),
                AuditEntry.actor_role.ilike(pattern),
                AuditEntry.object_type.ilike(pattern),
                AuditEntry.object_id.ilike(pattern),
            )
        )
    if action:
        filters.append(AuditEntry.action.ilike(_search_pattern(action)))
    if actor_role:
        filters.append(AuditEntry.actor_role == actor_role.strip())
    if object_type:
        filters.append(AuditEntry.object_type == object_type.strip())
    if date_from is not None:
        filters.append(AuditEntry.occurred_at >= datetime.combine(date_from, time.min, tzinfo=UTC))
    if date_to is not None:
        filters.append(
            AuditEntry.occurred_at
            < datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=UTC)
        )
    total = session.scalar(select(func.count()).select_from(AuditEntry).where(*filters)) or 0
    entries = session.scalars(
        select(AuditEntry)
        .where(*filters)
        .order_by(AuditEntry.occurred_at.desc(), AuditEntry.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return AdminAuditPage(
        items=[AdminAuditItem.model_validate(entry) for entry in entries],
        total=int(total),
        limit=limit,
        offset=offset,
    )


@router.get("/catalog/billers", response_model=AdminCatalogResponse)
def admin_catalog(_admin: Admin, request: Request, session: SessionDep):
    """Full catalog including inactive billers, services and input fields."""
    fee_config_service = getattr(request.app.state, "fee_config_service", None)
    if fee_config_service is not None and hasattr(fee_config_service, "current"):
        fee_rules = fee_config_service.current(session)
    else:
        fee_rules = FeeConfigRepository().load(session)
    fee_keys = set(fee_rules.fees)
    billers = list(session.scalars(select(Biller).order_by(Biller.code)).all())
    biller_ids = [biller.id for biller in billers]
    services = (
        list(
            session.scalars(
                select(BillerService)
                .where(BillerService.biller_id.in_(biller_ids))
                .order_by(BillerService.public_id)
            ).all()
        )
        if biller_ids
        else []
    )
    service_ids = [service.id for service in services]
    fields = (
        list(
            session.scalars(
                select(ServiceInputField)
                .where(ServiceInputField.service_id.in_(service_ids))
                .order_by(ServiceInputField.display_order, ServiceInputField.name)
            ).all()
        )
        if service_ids
        else []
    )
    fields_by_service: dict[UUID, list[AdminCatalogField]] = {sid: [] for sid in service_ids}
    for field in fields:
        fields_by_service[field.service_id].append(
            AdminCatalogField(
                id=field.id,
                name=field.name,
                label=field.label,
                display_order=field.display_order,
                is_required=field.is_required,
                validation_pattern=field.validation_pattern,
            )
        )
    services_by_biller: dict[UUID, list[AdminCatalogService]] = {bid: [] for bid in biller_ids}
    biller_by_id = {biller.id: biller for biller in billers}
    for service in services:
        biller = biller_by_id[service.biller_id]
        fee_rule_configured = (
            service.public_id in fee_keys or biller.code.strip().upper() in fee_keys
        )
        services_by_biller[service.biller_id].append(
            AdminCatalogService(
                public_id=service.public_id,
                name=service.name,
                identifier_field=service.identifier_field,
                min_amount=service.min_amount,
                max_amount=service.max_amount,
                customer_sets_amount=service.customer_sets_amount,
                active=service.active,
                fee_rule_configured=fee_rule_configured,
                input_fields=fields_by_service[service.id],
            )
        )
    return AdminCatalogResponse(
        billers=[
            AdminCatalogBiller(
                code=biller.code,
                name=biller.name,
                category=biller.category,
                integration_style=biller.integration_style,
                active=biller.active,
                adapter_supported=is_biller_supported(biller.code),
                services=services_by_biller[biller.id],
            )
            for biller in billers
        ]
    )
