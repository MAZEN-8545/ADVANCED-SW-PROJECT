"""Strict Egyptian mobile validation on registration and login."""


import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet import models as wallet_models  # noqa: F401
from app.accounts_wallet.models import Account
from app.main import create_app
from app.shared.auth import TokenAuth
from app.shared.db import Base, get_session

MESSAGE = "Enter a valid Egyptian mobile number: 11 digits starting with 010, 011, 012, or 015."
SECRET = "phone-validation-test-secret-at-least-32-characters"


@pytest.fixture()
def phone_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    auth = TokenAuth(SECRET)
    application = create_app(auth=auth)

    def override():
        with sessions() as session:
            yield session

    application.dependency_overrides[get_session] = override
    with TestClient(application) as client:
        yield client, sessions
    application.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.mark.parametrize("prefix", ["010", "011", "012", "015"])
def test_registration_accepts_each_supported_egyptian_prefix(phone_env, prefix):
    client, sessions = phone_env
    phone = f"{prefix}12345678"

    response = client.post(
        "/accounts/customers",
        json={"phone_number": phone, "password": "CorrectHorse1!", "display_name": "Valid"},
    )

    assert response.status_code == 201, response.text
    assert response.json()["phone_number"] == phone
    with sessions() as session:
        assert session.scalar(select(Account.phone_number)) == phone


@pytest.mark.parametrize("prefix", ["010", "011", "012", "015"])
def test_login_accepts_each_supported_egyptian_prefix(phone_env, prefix):
    client, _ = phone_env
    phone = f"{prefix}87654321"
    client.post(
        "/accounts/customers",
        json={"phone_number": phone, "password": "CorrectHorse1!", "display_name": "Valid"},
    )

    response = client.post(
        "/auth/token", json={"phone_number": phone, "password": "CorrectHorse1!"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["role"] == "customer"


@pytest.mark.parametrize(
    ("label", "phone"),
    [
        ("unsupported 013", "01312345678"),
        ("unsupported 014", "01412345678"),
        ("unsupported 016", "01612345678"),
        ("unsupported 019", "01912345678"),
        ("wrong country code", "201012345678"),
        ("missing leading zero", "1012345678"),
        ("ten digits", "0101234567"),
        ("twelve digits", "010123456789"),
        ("twenty digits", "01012345678901234567"),
        ("letters", "0101234ABCD"),
        ("space inside", "010 12345678"),
        ("leading space", " 01012345678"),
        ("trailing space", "01012345678 "),
        ("plus sign", "+01012345678"),
        ("dash", "010-12345678"),
        ("non-ascii digits", "٠١٠١٢٣٤٥٦٧٨"),
        ("empty", ""),
    ],
)
def test_registration_rejects_invalid_numbers_with_exact_message(phone_env, label, phone):
    client, sessions = phone_env

    response = client.post(
        "/accounts/customers",
        json={"phone_number": phone, "password": "CorrectHorse1!", "display_name": label},
    )

    assert response.status_code == 422, response.text
    assert MESSAGE in response.text
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(Account)) == 0


@pytest.mark.parametrize(
    "phone",
    [
        "01312345678",
        "01412345678",
        "0101234567",
        "010123456789",
        "0101234ABCD",
        "010 12345678",
        " 01012345678",
        "01012345678 ",
        "010-12345678",
    ],
)
def test_login_rejects_invalid_numbers_with_exact_message(phone_env, phone):
    client, _ = phone_env

    response = client.post("/auth/token", json={"phone_number": phone, "password": "x"})

    assert response.status_code == 422, response.text
    assert MESSAGE in response.text


def test_invalid_phone_is_never_truncated_into_a_valid_account(phone_env):
    client, sessions = phone_env

    response = client.post(
        "/accounts/customers",
        json={
            "phone_number": "010123456789999",
            "password": "CorrectHorse1!",
            "display_name": "Too Long",
        },
    )

    assert response.status_code == 422
    assert MESSAGE in response.text
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(Account)) == 0
