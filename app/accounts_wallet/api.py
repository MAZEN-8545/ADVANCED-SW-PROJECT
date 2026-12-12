"""FastAPI boundary for Accounts & Wallet."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.accounts_wallet.errors import (
    AccountBlockedError,
    AccountNotFoundError,
    PhoneAlreadyRegisteredError,
    TerminalCodeAlreadyRegisteredError,
    WalletError,
    WalletNotFoundError,
)
from app.accounts_wallet.schemas import (
    AccountResponse,
    AgentCreate,
    AgentResponse,
    CustomerCreate,
    WalletBalanceResponse,
    WalletTransactionsPage,
)
from app.accounts_wallet.service import (
    WalletService,
    find_account,
    register_agent,
    register_customer,
)
from app.payment_processing.contracts import AuthPort, Principal
from app.shared.db import get_session

router = APIRouter(tags=["accounts"])
bearer = HTTPBearer(auto_error=False)

SessionDep = Annotated[Session, Depends(get_session)]
STAFF_ROLES = frozenset({"support", "admin"})


def wallet_error_handler(_request: Request, error: WalletError) -> JSONResponse:
    status_code = 400
    for error_type, mapped_status in (
        (PhoneAlreadyRegisteredError, 409),
        (TerminalCodeAlreadyRegisteredError, 409),
        (AccountBlockedError, 403),
        (AccountNotFoundError, 404),
        (WalletNotFoundError, 404),
    ):
        if isinstance(error, error_type):
            status_code = mapped_status
            break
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


def payer_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role not in {"customer", "agent"}:
        raise HTTPException(403, "payer role required")
    return principal


def admin_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role != "admin":
        raise HTTPException(403, "admin role required")
    return principal


Caller = Annotated[Principal, Depends(get_principal)]
Payer = Annotated[Principal, Depends(payer_only)]
Admin = Annotated[Principal, Depends(admin_only)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


@router.post("/accounts/customers", response_model=AccountResponse, status_code=201)
def create_customer(body: CustomerCreate, session: SessionDep):
    account, _wallet = register_customer(
        session,
        phone_number=body.phone_number,
        display_name=body.display_name,
        email=body.email,
    )
    session.commit()
    return account


@router.post("/accounts/agents", response_model=AgentResponse, status_code=201)
def create_agent(body: AgentCreate, _admin: Admin, session: SessionDep):
    agent, _wallet = register_agent(
        session,
        phone_number=body.phone_number,
        display_name=body.display_name,
        email=body.email,
        terminal_code=body.terminal_code,
        shop_name=body.shop_name,
        shop_address=body.shop_address,
    )
    session.commit()
    return agent


@router.get("/accounts/me", response_model=AccountResponse)
def read_my_account(caller: Caller, session: SessionDep):
    return find_account(session, caller.account_id)


@router.get("/accounts/{account_id}", response_model=AccountResponse)
def read_account(account_id: UUID, caller: Caller, session: SessionDep):
    if caller.account_id != account_id and caller.role not in STAFF_ROLES:
        raise HTTPException(403, "forbidden")
    return find_account(session, account_id)


@router.get("/wallet/balance", response_model=WalletBalanceResponse)
def read_wallet_balance(caller: Payer, session: SessionDep):
    service = WalletService(session)
    wallet = service.wallet_for_account(caller.account_id)
    balances = service.balances(wallet.id)
    return WalletBalanceResponse(
        available=balances.available,
        held=balances.held,
        currency=wallet.currency,
    )


@router.get("/wallet/transactions", response_model=WalletTransactionsPage)
def list_wallet_transactions(
    caller: Payer,
    session: SessionDep,
    limit: Limit = 20,
    offset: Offset = 0,
):
    service = WalletService(session)
    wallet = service.wallet_for_account(caller.account_id)
    items, total = service.history_page(wallet.id, limit=limit, offset=offset)
    return WalletTransactionsPage(items=items, total=total, limit=limit, offset=offset)
