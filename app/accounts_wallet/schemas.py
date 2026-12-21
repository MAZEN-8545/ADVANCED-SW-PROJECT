"""Pydantic request and response schemas for Accounts & Wallet HTTP APIs."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

from app.accounts_wallet.models import (
    AccountKind,
    AccountStatus,
    LedgerEntryType,
    TopUpMethod,
    TopUpStatus,
    VerificationLevel,
)
from app.shared.validators import EgyptianMobile

# Egyptian mobile numbers: exactly 11 digits with a 010, 011, 012 or 015 prefix.
PhoneNumber = EgyptianMobile
# Self-service password rules: required, 8-128 characters, never trimmed or normalized.
Password = Annotated[str, StringConstraints(min_length=8, max_length=128)]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
EmailAddress = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]


class CustomerCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone_number: PhoneNumber
    password: Password
    display_name: DisplayName
    email: EmailAddress | None = None


class AgentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone_number: PhoneNumber
    password: Password
    display_name: DisplayName
    email: EmailAddress | None = None
    terminal_code: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)
    ]
    shop_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]
    shop_address: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]


VerificationOutcome = Literal["approved", "rejected"]


class VerificationRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    simulated_outcome: VerificationOutcome


class VerificationUpgradeResponse(BaseModel):
    outcome: VerificationOutcome
    verification_level: VerificationLevel
    reason: str | None


class AccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: AccountKind
    display_name: str
    phone_number: str | None
    email: str | None
    status: AccountStatus
    block_reason: str | None
    blocked_until: AwareDatetime | None
    verification_level: VerificationLevel | None


class AccountBlockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    blocked_until: datetime | None = None

    @field_validator("blocked_until")
    @classmethod
    def _require_aware_expiry(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("blocked_until must include a timezone")
        return value.astimezone(UTC)


class AccountStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: AccountStatus
    block_reason: str | None
    blocked_until: datetime | None


class AgentResponse(AccountResponse):
    terminal_code: str | None
    shop_name: str | None
    shop_address: str | None


class WalletBalanceResponse(BaseModel):
    available: Decimal
    held: Decimal
    currency: str


class LedgerEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    type: LedgerEntryType
    available_delta: Decimal
    held_delta: Decimal
    reference: str | None
    description: str
    created_at: datetime


class WalletTransactionsPage(BaseModel):
    items: list[LedgerEntryResponse]
    total: int
    limit: int
    offset: int


class CardTopUpRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    card_token: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
    ]


class AgentTopUpRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_phone_number: PhoneNumber
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)


class TopUpResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    status: TopUpStatus
    method: TopUpMethod
    amount: Decimal
    reference: str
    failure_reason: str | None
    ledger_entry_id: UUID | None
    created_at: datetime
