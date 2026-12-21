"""Self-service bearer token issuance and renewal (A27).

A customer or agent proves identity with their registered phone number and password;
the role is derived from the stored account kind, never from the request. Staff tokens
are minted by an operator with ``scripts/issue_token.py``. Blocked accounts can still
obtain a token so they can read balance and history; Fraud Checks and Wallet reject
their money movements (A24).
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
from app.admin.models import AdminAccount, AdminRole
from app.admin.schemas import AdminLoginRequest, AdminProfile, AdminTokenResponse
from app.admin.service import authenticate_admin, find_admin
from app.shared.audit import record_audit
from app.shared.auth import Caller, Staff, TokenAuth
from app.shared.db import get_session
from app.shared.passwords import verify_password
from app.shared.validators import EgyptianMobile

router = APIRouter(prefix="/auth", tags=["auth"])
SessionDep = Annotated[Session, Depends(get_session)]

_ROLE_BY_KIND = {AccountKind.CUSTOMER: "customer", AccountKind.AGENT: "agent"}


class TokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone_number: EgyptianMobile
    password: str = Field(min_length=1, max_length=128)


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


def _admin_role(account: AdminAccount) -> str:
    return "admin" if account.role is AdminRole.ADMIN else "support"


@router.post("/token", response_model=TokenResponse)
def issue_token(body: TokenRequest, issuer: Issuer, session: SessionDep) -> TokenResponse:
    """Exchange a registered phone number and password for a bearer token."""
    try:
        account = find_account_by_phone(session, body.phone_number)
    except AccountNotFoundError:
        raise HTTPException(401, "invalid credentials") from None
    if not verify_password(body.password, account.password_hash):
        raise HTTPException(401, "invalid credentials")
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
    elif caller.role in {"support", "admin"}:
        # Persistent staff accounts must stay active and keep the same role. Legacy
        # operator tokens without an admin_accounts row keep the original behaviour.
        admin = find_admin(session, caller.account_id)
        if admin is not None and (not admin.active or _admin_role(admin) != caller.role):
            raise HTTPException(401, "invalid credentials")
    return _response(issuer, caller.account_id, caller.role)


@router.post("/admin/token", response_model=AdminTokenResponse)
def issue_admin_token(
    body: AdminLoginRequest,
    issuer: Issuer,
    session: SessionDep,
) -> AdminTokenResponse:
    """Exchange provisioned staff credentials for a signed admin or support token."""
    account = authenticate_admin(session, body.username, body.password)
    if account is None:
        raise HTTPException(401, "invalid credentials")
    role = _admin_role(account)
    record_audit(
        session,
        actor_id=account.id,
        actor_role=role,
        action="ADMIN_LOGIN",
        object_type="admin_account",
        object_id=account.id,
        details={"username": account.username},
    )
    session.commit()
    return AdminTokenResponse(
        access_token=issuer.issue(account.id, role),
        expires_in=issuer.ttl_seconds,
        role=role,
        account_id=account.id,
        username=account.username,
        display_name=account.display_name,
    )


@router.get("/admin/me", response_model=AdminProfile)
def admin_profile(staff: Staff, session: SessionDep) -> AdminProfile:
    """Return the provisioned staff profile for the current admin/support token."""
    account = find_admin(session, staff.account_id)
    if account is None:
        raise HTTPException(404, "admin account not found")
    if not account.active:
        raise HTTPException(401, "invalid credentials")
    return AdminProfile(
        id=account.id,
        username=account.username,
        display_name=account.display_name,
        role=_admin_role(account),
        active=account.active,
        last_login_at=account.last_login_at,
    )
