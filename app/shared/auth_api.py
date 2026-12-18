"""Self-service bearer token issuance and renewal (A27).

A customer or agent proves identity with their registered phone number; the role is
derived from the stored account kind, never from the request. Staff tokens are minted
by an operator with ``scripts/issue_token.py``. Blocked accounts can still obtain a
token so they can read balance and history; Fraud Checks and Wallet reject their money
movements (A24).
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.accounts_wallet.errors import AccountNotFoundError
from app.accounts_wallet.models import AccountKind
from app.accounts_wallet.service import find_account, find_account_by_phone
from app.shared.auth import Caller, TokenAuth
from app.shared.db import get_session

router = APIRouter(prefix="/auth", tags=["auth"])
SessionDep = Annotated[Session, Depends(get_session)]

_ROLE_BY_KIND = {AccountKind.CUSTOMER: "customer", AccountKind.AGENT: "agent"}


class TokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone_number: str = Field(min_length=1, max_length=20)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    role: str
    account_id: UUID


def get_issuer(request: Request) -> TokenAuth:
    auth = getattr(request.app.state, "auth", None)
    if not isinstance(auth, TokenAuth):
        raise HTTPException(503, "token issuance is not configured")
    return auth


Issuer = Annotated[TokenAuth, Depends(get_issuer)]


def _role_for(account: object) -> str:
    role = _ROLE_BY_KIND.get(getattr(account, "kind", None))
    if role is None:
        raise HTTPException(401, "invalid credentials")
    return role


def _response(issuer: TokenAuth, account_id: UUID, role: str) -> TokenResponse:
    return TokenResponse(
        access_token=issuer.issue(account_id, role),
        expires_in=issuer.ttl_seconds,
        role=role,
        account_id=account_id,
    )


@router.post("/token", response_model=TokenResponse)
def issue_token(body: TokenRequest, issuer: Issuer, session: SessionDep) -> TokenResponse:
    """Exchange a registered phone number for a bearer token."""
    try:
        account = find_account_by_phone(session, body.phone_number)
    except AccountNotFoundError:
        raise HTTPException(401, "invalid credentials") from None
    return _response(issuer, account.id, _role_for(account))


@router.post("/refresh", response_model=TokenResponse)
def refresh_token(caller: Caller, issuer: Issuer, session: SessionDep) -> TokenResponse:
    """Issue a fresh token for the authenticated principal while the current one is valid."""
    if caller.role in {"customer", "agent"}:
        try:
            account = find_account(session, caller.account_id)
        except AccountNotFoundError:
            raise HTTPException(401, "invalid credentials") from None
        if _role_for(account) != caller.role:
            raise HTTPException(401, "invalid credentials")
    return _response(issuer, caller.account_id, caller.role)
