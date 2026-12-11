"""Accounts and Wallet application services.

Transaction contract: services never commit or roll back. The caller owns the transaction,
so future payment code can atomically run fraud checks, hold funds and record audit data.
"""

from sqlalchemy.orm import Session

from app.accounts_wallet.models import AccountKind, Customer, VerificationLevel, Wallet


def register_customer(
    session: Session,
    *,
    phone_number: str,
    display_name: str,
    email: str | None = None,
) -> tuple[Customer, Wallet]:
    """Create a customer and the matching empty EGP wallet.

    The phone number is unique at database level. Duplicate handling is added with its own
    test and user-facing error; this function currently implements only the happy path.
    """
    customer = Customer(
        kind=AccountKind.CUSTOMER,
        display_name=display_name,
        phone_number=phone_number,
        email=email,
        verification_level=VerificationLevel.BASIC,
    )
    session.add(customer)
    session.flush()

    wallet = Wallet(account_id=customer.id, currency="EGP")
    session.add(wallet)
    session.flush()

    return customer, wallet
