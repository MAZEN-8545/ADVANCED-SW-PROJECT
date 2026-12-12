"""FastAPI boundary for Accounts & Wallet."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.accounts_wallet.errors import PhoneAlreadyRegisteredError, WalletError
from app.accounts_wallet.schemas import AccountResponse, CustomerCreate
from app.accounts_wallet.service import register_customer
from app.shared.db import get_session

router = APIRouter(tags=["accounts"])

SessionDep = Annotated[Session, Depends(get_session)]

_ERROR_STATUS = {PhoneAlreadyRegisteredError: 409}


def wallet_error_handler(_request: Request, error: WalletError) -> JSONResponse:
    return JSONResponse(
        status_code=_ERROR_STATUS.get(type(error), 400),
        content={"detail": str(error)},
    )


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
