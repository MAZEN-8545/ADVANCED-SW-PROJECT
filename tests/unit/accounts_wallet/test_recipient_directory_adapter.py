"""Accounts & Wallet adapter implementing Notifications' RecipientDirectory."""

from uuid import uuid4

import pytest
from sqlalchemy.exc import OperationalError

from app.accounts_wallet import adapter
from app.accounts_wallet.service import register_customer
from app.notifications.observers import Recipient


class ExplodingSession:
    """Session double whose account lookup fails as a database error."""

    def get(self, *args, **kwargs):
        raise OperationalError(
            "SELECT accounts",
            {},
            RuntimeError("database unavailable"),
        )


def test_lookup_returns_recipient_dto_for_existing_account(db_session):
    account, _ = register_customer(
        db_session,
        phone_number="01000000300",
        display_name="Recipient Customer",
        email="recipient@example.com",
        password="CorrectHorse1!",
    )
    directory = adapter.RecipientDirectoryAdapter()

    result = directory.lookup(db_session, account.id)

    assert isinstance(result, Recipient)
    assert result.account_id == account.id


def test_lookup_maps_phone_number_and_email(db_session):
    account, _ = register_customer(
        db_session,
        phone_number="01000000301",
        display_name="Contact Customer",
        email="contact@example.com",
        password="CorrectHorse1!",
    )
    email_missing, _ = register_customer(
        db_session,
        phone_number="01000000302",
        display_name="No Email Customer",
        password="CorrectHorse1!",
    )
    directory = adapter.RecipientDirectoryAdapter()

    result = directory.lookup(db_session, account.id)
    no_email_result = directory.lookup(db_session, email_missing.id)

    assert result is not None
    assert result.phone_number == "01000000301"
    assert result.email == "contact@example.com"
    assert no_email_result is not None
    assert no_email_result.phone_number == "01000000302"
    assert no_email_result.email is None


def test_lookup_returns_none_for_missing_account(db_session):
    directory = adapter.RecipientDirectoryAdapter()

    assert directory.lookup(db_session, uuid4()) is None


def test_lookup_propagates_unrelated_database_errors():
    directory = adapter.RecipientDirectoryAdapter()

    with pytest.raises(OperationalError, match="database unavailable"):
        directory.lookup(ExplodingSession(), uuid4())
