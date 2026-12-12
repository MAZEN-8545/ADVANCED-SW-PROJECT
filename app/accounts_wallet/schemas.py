"""Pydantic request and response schemas for Accounts & Wallet HTTP APIs."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.accounts_wallet.models import (
    AccountKind,
    AccountStatus,
    LedgerEntryType,
    VerificationLevel,
)

PhoneNumber = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
EmailAddress = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]


class CustomerCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone_number: PhoneNumber
    display_name: DisplayName
    email: EmailAddress | None = None


class AgentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone_number: PhoneNumber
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


class AccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: AccountKind
    display_name: str
    phone_number: str | None
    email: str | None
    status: AccountStatus
    verification_level: VerificationLevel | None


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
