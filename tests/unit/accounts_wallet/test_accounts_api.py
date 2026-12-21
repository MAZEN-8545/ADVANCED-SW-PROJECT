"""HTTP contract for customer registration (US-01)."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet import models  # noqa: F401  (register wallet tables)
from app.accounts_wallet.models import Account, AccountKind, VerificationLevel, Wallet
from app.main import create_app
from app.shared.db import Base, get_session


@pytest.fixture()
def api_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    testing_session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)

    def override():
        with testing_session() as session:
            yield session

    application = create_app()
    application.dependency_overrides[get_session] = override

    with TestClient(application) as client:
        yield client, testing_session

    application.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


def _payload(**overrides):
    payload = {
        "phone_number": "01000000101",
        "password": "CorrectHorse1!",
        "display_name": "Nour Adel",
    }
    payload.update(overrides)
    return payload


def test_create_customer_returns_201_and_creates_account_with_empty_wallet(api_env):
    client, testing_session = api_env

    response = client.post("/accounts/customers", json=_payload())

    assert response.status_code == 201
    body = response.json()
    assert body["phone_number"] == "01000000101"
    assert body["display_name"] == "Nour Adel"
    assert body["kind"] == AccountKind.CUSTOMER.value
    assert body["status"] == "ACTIVE"
    assert body["verification_level"] == VerificationLevel.BASIC.value
    assert body["email"] is None

    with testing_session() as session:
        account = session.scalar(select(Account))
        wallet = session.scalar(select(Wallet))
        assert account is not None
        assert str(account.id) == body["id"]
        assert wallet is not None
        assert wallet.account_id == account.id
        assert wallet.currency == "EGP"


def test_create_customer_rejects_duplicate_phone_with_409(api_env):
    client, testing_session = api_env
    first = client.post("/accounts/customers", json=_payload())
    assert first.status_code == 201

    second = client.post("/accounts/customers", json=_payload(display_name="Another Name"))

    assert second.status_code == 409
    assert second.json() == {"detail": "phone already registered"}
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(Account)) == 1
        assert session.scalar(select(func.count()).select_from(Wallet)) == 1


def test_create_customer_rejects_whitespace_and_non_digits_in_phone(api_env):
    client, testing_session = api_env

    response = client.post(
        "/accounts/customers",
        json=_payload(phone_number="  01000000102  ", display_name="  Nour Adel  "),
    )

    assert response.status_code == 422
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(Account)) == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"display_name": "Missing Phone"},
        {"phone_number": "", "display_name": "Empty Phone"},
        {"phone_number": "01000000103", "display_name": ""},
        {
            "phone_number": "01000000104",
            "display_name": "Too Long",
            "unexpected": "field",
        },
        {"phone_number": "0" * 21, "display_name": "Too Long Phone"},
        {"phone_number": "0100000ABCD", "display_name": "Letters In Phone"},
        {"phone_number": "0100 000105", "display_name": "Space In Phone"},
        {"phone_number": "0100+000106", "display_name": "Symbol In Phone"},
        {k: v for k, v in _payload().items() if k != "password"},
        _payload(password="short"),
        _payload(password="x" * 129),
    ],
    ids=[
        "missing-phone",
        "empty-phone",
        "empty-name",
        "extra-field",
        "long-phone",
        "letters-in-phone",
        "space-in-phone",
        "symbol-in-phone",
        "missing-password",
        "short-password",
        "long-password",
    ],
)
def test_create_customer_validates_input(api_env, payload):
    client, testing_session = api_env

    response = client.post("/accounts/customers", json=payload)

    assert response.status_code == 422
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(Account)) == 0


def test_create_customer_does_not_accept_clients_supplied_id(api_env):
    client, _ = api_env

    response = client.post("/accounts/customers", json=_payload(id=str(uuid4())))

    assert response.status_code == 422
