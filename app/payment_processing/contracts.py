"""Ports consumed by Payment Processing; owners implement them at composition time."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from sqlalchemy.orm import Session

from app.biller_integration.base import BillerInquiry, BillerRequest, BillerResult


@dataclass(frozen=True)
class Principal:
    account_id: UUID
    role: str


@dataclass(frozen=True)
class PayableService:
    service_id: str
    biller_code: str
    customer_identifier: str
    customer_sets_amount: bool = False


@dataclass(frozen=True)
class PaymentFee:
    fee: Decimal
    commission: Decimal = Decimal("0.00")


@dataclass(frozen=True)
class PaymentNotice:
    id: UUID
    reference: UUID
    recipient: UUID
    kind: str
    reason: str | None


class PaymentError(Exception):
    """Expected application error translated by the HTTP boundary."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code


class FeeConfigurationError(ValueError):
    """The payable service has no usable fee rule configured."""


class InquiryRefused(Exception):
    """The biller explicitly refused inquiry; message is safe to show the customer."""


class CatalogPort(Protocol):
    def payable(
        self, session: Session, service_id: str, fields: Mapping[str, str]
    ) -> PayableService:
        """Validate service, biller and fields or raise PaymentError."""


class WalletPort(Protocol):
    """All writes participate in the caller's transaction; no external I/O or commit."""

    def lock_payer(self, session: Session, payer: UUID) -> None:
        """Serialize attempts and money movements on the payer's wallet row."""

    def hold(self, session: Session, payer: UUID, reference: UUID, total: Decimal) -> bool:
        """False only for insufficient funds; leave no writes on False."""

    def capture(self, session: Session, payer: UUID, reference: UUID, total: Decimal) -> None: ...

    def release(self, session: Session, payer: UUID, reference: UUID, total: Decimal) -> None: ...

    def credit_refund(
        self, session: Session, payer: UUID, reference: UUID, total: Decimal, approved_by: UUID
    ) -> None: ...

    def history(self, session: Session, reference: UUID) -> list[dict]: ...


class FraudPort(Protocol):
    def rejection_reason(
        self, session: Session, payer: Principal, reference: UUID, amount: Decimal
    ) -> str | None:
        """Run under the payer lock, exclude this reference, and record this attempt once."""


class FeesPort(Protocol):
    def quote(
        self, session: Session, service: PayableService, amount: Decimal, payer: Principal
    ) -> PaymentFee: ...

    def settle(self, session: Session, payer: UUID, reference: UUID, fee: PaymentFee) -> None: ...

    def reverse(
        self, session: Session, payer: UUID, reference: UUID, fee: PaymentFee, approved_by: UUID
    ) -> None: ...


class BillerPort(Protocol):
    async def inquire(self, service: PayableService) -> BillerInquiry | Decimal: ...

    async def pay(self, biller_code: str, request: BillerRequest) -> BillerResult: ...

    async def query_status(self, biller_code: str, reference: str) -> BillerResult:
        """Read-only, by PayLink reference. Missing/non-authoritative results are UNKNOWN."""

    async def verify_callback(
        self, biller_code: str, headers: Mapping[str, str], body: bytes
    ) -> bool:
        """Authenticate the original callback using the biller's agreed contract."""


class NotificationPort(Protocol):
    def enqueue(self, session: Session, notice: PaymentNotice) -> None:
        """Persist a delivery request in this transaction, using notice.id for deduplication."""

    def history(self, session: Session, reference: UUID) -> list[dict]: ...


class AuthPort(Protocol):
    def authenticate(self, token: str) -> Principal | None: ...


@dataclass(frozen=True)
class PaymentPorts:
    auth: AuthPort
    catalog: CatalogPort
    wallet: WalletPort
    fraud: FraudPort
    fees: FeesPort
    billers: BillerPort
    notifications: NotificationPort
