"""FastAPI boundary for Accounts & Wallet."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.accounts_wallet.errors import (
    AccountAlreadyBlockedError,
    AccountBlockedError,
    AccountNotBlockedError,
    AccountNotFoundError,
    CustomerOnlyError,
    IdempotencyConflictError,
    InvalidBlockedUntilError,
    InvalidBlockReasonError,
    InvalidCardError,
    InvalidIdempotencyKeyError,
    InvalidVerificationOutcomeError,
    PhoneAlreadyRegisteredError,
    TerminalCodeAlreadyRegisteredError,
    WalletError,
    WalletNotFoundError,
)
from app.accounts_wallet.models import Account, AccountStatus, Agent, TopUpStatus
from app.accounts_wallet.schemas import (
    AccountBlockRequest,
    AccountResponse,
    AccountStatusResponse,
    AgentCreate,
    AgentResponse,
    AgentTopUpRequest,
    CardTopUpRequest,
    CustomerCreate,
    TopUpResponse,
    VerificationRequestCreate,
    VerificationUpgradeResponse,
    WalletBalanceResponse,
    WalletTransactionsPage,
)
from app.accounts_wallet.service import (
    WalletService,
    block_account,
    find_account,
    register_agent,
    register_customer,
    request_verification_upgrade,
    unblock_account,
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
        (IdempotencyConflictError, 409),
        (AccountAlreadyBlockedError, 409),
        (AccountNotBlockedError, 409),
        (AccountBlockedError, 403),
        (CustomerOnlyError, 403),
        (AccountNotFoundError, 404),
        (WalletNotFoundError, 404),
        (InvalidBlockReasonError, 422),
        (InvalidBlockedUntilError, 422),
        (InvalidCardError, 422),
        (InvalidIdempotencyKeyError, 422),
        (InvalidVerificationOutcomeError, 422),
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


def staff_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role not in STAFF_ROLES:
        raise HTTPException(403, "staff role required")
    return principal


def agent_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role != "agent":
        raise HTTPException(403, "agent role required")
    return principal


def customer_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role != "customer":
        raise HTTPException(403, "customer role required")
    return principal


Caller = Annotated[Principal, Depends(get_principal)]
Payer = Annotated[Principal, Depends(payer_only)]
Admin = Annotated[Principal, Depends(admin_only)]
Staff = Annotated[Principal, Depends(staff_only)]
AgentPayer = Annotated[Principal, Depends(agent_only)]
Customer = Annotated[Principal, Depends(customer_only)]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=64)]


def _account_response(account: Account) -> AccountResponse:
    """Project effective status and current block metadata without mutating the ORM row."""
    status = (
        AccountStatus.BLOCKED if account.is_blocked_at(datetime.now(UTC)) else AccountStatus.ACTIVE
    )
    blocked_until = account.blocked_until
    if blocked_until is not None:
        if blocked_until.tzinfo is None or blocked_until.utcoffset() is None:
            blocked_until = blocked_until.replace(tzinfo=UTC)
        else:
            blocked_until = blocked_until.astimezone(UTC)
    data = {
        "id": account.id,
        "kind": account.kind,
        "display_name": account.display_name,
        "phone_number": account.phone_number,
        "email": account.email,
        "status": status,
        "block_reason": account.block_reason,
        "blocked_until": blocked_until,
        "verification_level": account.verification_level,
    }
    if isinstance(account, Agent):
        return AgentResponse(
            **data,
            terminal_code=account.terminal_code,
            shop_name=account.shop_name,
            shop_address=account.shop_address,
        )
    return AccountResponse(**data)


@router.post("/accounts/customers", response_model=AccountResponse, status_code=201)
def create_customer(body: CustomerCreate, session: SessionDep):
    account, _wallet = register_customer(
        session,
        phone_number=body.phone_number,
        display_name=body.display_name,
        email=body.email,
    )
    session.commit()
    return _account_response(account)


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
        actor_id=_admin.account_id,
        actor_role=_admin.role,
    )
    session.commit()
    return _account_response(agent)


@router.get("/accounts/me", response_model=AccountResponse)
def read_my_account(caller: Caller, session: SessionDep):
    return _account_response(find_account(session, caller.account_id))


@router.post("/accounts/me/verification-requests", response_model=VerificationUpgradeResponse)
def create_verification_request(
    body: VerificationRequestCreate,
    customer: Customer,
    session: SessionDep,
):
    result = request_verification_upgrade(
        session,
        customer.account_id,
        simulated_outcome=body.simulated_outcome,
        actor_id=customer.account_id,
        actor_role=customer.role,
    )
    session.commit()
    return VerificationUpgradeResponse(
        outcome=result.outcome,
        verification_level=result.account.verification_level,
        reason=result.reason,
    )


@router.get("/accounts/{account_id}", response_model=AccountResponse)
def read_account(account_id: UUID, caller: Caller, session: SessionDep):
    if caller.account_id != account_id and caller.role not in STAFF_ROLES:
        raise HTTPException(403, "forbidden")
    return _account_response(find_account(session, account_id))


@router.post("/accounts/{account_id}/block", response_model=AccountStatusResponse)
def block_account_route(
    account_id: UUID,
    body: AccountBlockRequest,
    staff: Staff,
    session: SessionDep,
):
    account = block_account(
        session,
        account_id,
        reason=body.reason,
        blocked_until=body.blocked_until,
        actor_id=staff.account_id,
        actor_role=staff.role,
    )
    session.commit()
    return account


@router.post("/accounts/{account_id}/unblock", response_model=AccountStatusResponse)
def unblock_account_route(account_id: UUID, staff: Staff, session: SessionDep):
    account = unblock_account(
        session,
        account_id,
        actor_id=staff.account_id,
        actor_role=staff.role,
    )
    session.commit()
    return account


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


@router.post("/wallet/top-ups/card", response_model=TopUpResponse, status_code=201)
def top_up_with_card(
    body: CardTopUpRequest,
    caller: Payer,
    session: SessionDep,
    idempotency_key: IdempotencyKey,
):
    service = WalletService(session)
    top_up = service.top_up_by_card(
        caller.account_id,
        amount=body.amount,
        card_token=body.card_token,
        idempotency_key=idempotency_key,
        actor_id=caller.account_id,
        actor_role=caller.role,
    )
    session.commit()
    if top_up.status is TopUpStatus.FAILED:
        return JSONResponse(
            status_code=402,
            content={
                "detail": top_up.failure_reason or "card declined",
                "top_up_id": str(top_up.id),
                "status": top_up.status.value,
            },
        )
    return top_up


@router.post("/wallet/top-ups/agent", response_model=TopUpResponse, status_code=201)
def top_up_with_agent_cash(
    body: AgentTopUpRequest,
    caller: AgentPayer,
    session: SessionDep,
    idempotency_key: IdempotencyKey,
):
    service = WalletService(session)
    top_up = service.top_up_by_agent_cash(
        caller.account_id,
        customer_phone_number=body.customer_phone_number,
        amount=body.amount,
        idempotency_key=idempotency_key,
        actor_id=caller.account_id,
        actor_role=caller.role,
    )
    session.commit()
    return top_up
