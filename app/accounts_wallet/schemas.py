"""Pydantic request and response schemas for Accounts & Wallet HTTP APIs."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.accounts_wallet.models import AccountKind, AccountStatus, VerificationLevel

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


class AccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    kind: AccountKind
    display_name: str
    phone_number: str | None
    email: str | None
    status: AccountStatus
    verification_level: VerificationLevel | None
