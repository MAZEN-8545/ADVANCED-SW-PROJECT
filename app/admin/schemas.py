"""Pydantic contracts for the staff authentication and Admin Portal APIs."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.accounts_wallet.models import AccountKind, AccountStatus, VerificationLevel
from app.biller_catalog.models import BillerCategory, IntegrationStyle
from app.payment_processing.state import PaymentStatus

Username = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]
Password = Annotated[str, StringConstraints(min_length=1, max_length=128)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class AdminLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Username
    password: Password


class AdminTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    role: Literal["admin", "support"]
    account_id: UUID
    username: str
    display_name: str


class AdminProfile(BaseModel):
    id: UUID
    username: str
    display_name: str
    role: Literal["admin", "support"]
    active: bool
    last_login_at: datetime | None


class AdminOverview(BaseModel):
    total_customers: int
    total_agents: int
    total_payments: int
    successful_payments: int
    failed_payments: int
    refunded_payments: int
    pending_payments: int
    refunds_pending: int
    refunds_approved: int
    total_transaction_value: Decimal
    fees_earned: Decimal
    commissions_paid: Decimal


class AdminAccountBase(BaseModel):
    id: UUID
    kind: AccountKind
    display_name: str
    phone_number: str | None
    email: str | None
    status: AccountStatus
    block_reason: str | None
    blocked_until: datetime | None
    verification_level: VerificationLevel | None
    wallet_available: Decimal
    wallet_held: Decimal


class AdminCustomer(AdminAccountBase):
    pass


class AdminAgent(AdminAccountBase):
    terminal_code: str | None
    shop_name: str | None
    shop_address: str | None


class AdminCustomerPage(BaseModel):
    items: list[AdminCustomer]
    total: int
    limit: int
    offset: int


class AdminAgentPage(BaseModel):
    items: list[AdminAgent]
    total: int
    limit: int
    offset: int


class AdminPaymentItem(BaseModel):
    reference: UUID
    inquiry_reference: UUID
    biller_code: str
    biller_reference: str | None
    amount: Decimal
    fee: Decimal
    total: Decimal
    status: PaymentStatus
    reason: str | None
    created_at: datetime
    updated_at: datetime
    query_attempts: int
    next_query_at: datetime | None
    payer_id: UUID
    payer_name: str | None
    payer_phone: str | None
    refund_requested: bool
    refund_approved: bool


class AdminPaymentPage(BaseModel):
    items: list[AdminPaymentItem]
    total: int
    limit: int
    offset: int


class AdminRefundItem(BaseModel):
    reference: UUID
    reason: str
    requested_at: datetime
    approved_at: datetime | None
    approved_by: UUID | None
    refunded_amount: Decimal | None
    payment_total: Decimal
    payment_status: PaymentStatus
    biller_code: str
    payer_id: UUID
    payer_name: str | None
    payer_phone: str | None


class AdminRefundPage(BaseModel):
    items: list[AdminRefundItem]
    total: int
    limit: int
    offset: int


class AdminAuditItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    occurred_at: datetime
    actor_id: UUID | None
    actor_role: str
    action: str
    reason: str | None
    object_type: str
    object_id: str
    details: dict


class AdminAuditPage(BaseModel):
    items: list[AdminAuditItem]
    total: int
    limit: int
    offset: int


class AdminCatalogField(BaseModel):
    id: UUID
    name: str
    label: str
    display_order: int
    is_required: bool
    validation_pattern: str | None


class AdminCatalogService(BaseModel):
    public_id: str
    name: str
    identifier_field: str
    min_amount: Decimal
    max_amount: Decimal
    customer_sets_amount: bool
    active: bool
    fee_rule_configured: bool
    input_fields: list[AdminCatalogField]


class AdminCatalogBiller(BaseModel):
    code: str
    name: str
    category: BillerCategory
    integration_style: IntegrationStyle | None
    active: bool
    adapter_supported: bool
    services: list[AdminCatalogService]


class AdminCatalogResponse(BaseModel):
    billers: list[AdminCatalogBiller]
