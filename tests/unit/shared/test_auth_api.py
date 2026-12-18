"""Token issuance, renewal and account-role derivation (A24, A27)."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet import models as wallet_models  # noqa: F401
from app.accounts_wallet.models import Account, AccountKind, Platform
from app.main import create_app
from app.shared import audit as audit_models  # noqa: F401
from app.shared.auth import TokenAuth
from app.shared.db import Base, get_session

SECRET = "unit-test-secret-that-is-at-least-32-characters-long"
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def _sqlite_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _disable_pysqlite_implicit_transactions(dbapi_connection, _record):
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin_explicitly(connection):
        connection.exec_driver_sql("BEGIN")

    return engine


@pytest.fixture()
def auth_env():
    engine = _sqlite_engine()
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    clock = SimpleNamespace(now=NOW)
    auth = TokenAuth(SECRET, ttl_seconds=300, clock=lambda: clock.now)
    application = create_app(auth=auth)

    def override():
        with sessions() as session:
            yield session

    application.dependency_overrides[get_session] = override
    with TestClient(application, raise_server_exceptions=False) as client:
        yield SimpleNamespace(client=client, sessions=sessions, auth=auth, clock=clock)
    application.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _register_customer(client, phone, name="Token Customer"):
    response = client.post(
        "/accounts/customers",
        json={"phone_number": phone, "display_name": name},
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


def test_customer_exchanges_registered_phone_for_bearer_token(auth_env):
    client = auth_env.client
    account_id = _register_customer(client, "01000002001")

    response = client.post("/auth/token", json={"phone_number": " 01000002001 "})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["role"] == "customer"
    assert body["account_id"] == str(account_id)
    assert body["expires_in"] == 300
    principal = auth_env.auth.authenticate(body["access_token"])
    assert principal is not None
    assert principal.account_id == account_id
    assert principal.role == "customer"
    balance = client.get("/wallet/balance", headers=_headers(body["access_token"]))
    assert balance.status_code == 200
    assert balance.json()["available"] == "0.00"
    assert balance.json()["held"] == "0.00"


def test_agent_phone_yields_agent_role_from_stored_account_kind(auth_env):
    client = auth_env.client
    admin_token = auth_env.auth.issue(uuid4(), "admin")
    created = client.post(
        "/accounts/agents",
        headers=_headers(admin_token),
        json={
            "phone_number": "01100002002",
            "display_name": "Token Agent",
            "terminal_code": "TOKEN-AGENT",
            "shop_name": "Shop",
            "shop_address": "Street",
        },
    )
    assert created.status_code == 201, created.text

    response = client.post("/auth/token", json={"phone_number": "01100002002"})

    assert response.status_code == 200, response.text
    assert response.json()["role"] == "agent"
    assert response.json()["account_id"] == created.json()["id"]


def test_unknown_phone_is_rejected_without_leaking_accounts(auth_env):
    response = auth_env.client.post("/auth/token", json={"phone_number": "01000002003"})

    assert response.status_code == 401
    assert response.json() == {"detail": "invalid credentials"}


def test_platform_account_cannot_obtain_a_token(auth_env):
    phone = "01000002004"
    with auth_env.sessions.begin() as session:
        session.add(Platform(id=uuid4(), display_name="Platform", phone_number=phone))

    response = auth_env.client.post("/auth/token", json={"phone_number": phone})

    assert response.status_code == 401
    assert response.json() == {"detail": "invalid credentials"}


def test_blocked_customer_can_log_in_to_read_but_cannot_top_up(auth_env):
    client = auth_env.client
    account_id = _register_customer(client, "01000002005")
    support_token = auth_env.auth.issue(uuid4(), "support")
    blocked = client.post(
        f"/accounts/{account_id}/block",
        headers=_headers(support_token),
        json={"reason": "suspected fraud"},
    )
    assert blocked.status_code == 200, blocked.text

    issued = client.post("/auth/token", json={"phone_number": "01000002005"})

    assert issued.status_code == 200, issued.text
    token = issued.json()["access_token"]
    assert client.get("/wallet/balance", headers=_headers(token)).status_code == 200
    top_up = client.post(
        "/wallet/top-ups/card",
        headers={**_headers(token), "Idempotency-Key": "blocked-topup"},
        json={"amount": "50.00", "card_token": "ok-card"},
    )
    assert top_up.status_code == 403
    assert top_up.json() == {"detail": "account blocked"}


def test_refresh_reissues_a_fresh_token_while_current_token_is_valid(auth_env):
    client = auth_env.client
    account_id = _register_customer(client, "01000002006")
    original = client.post("/auth/token", json={"phone_number": "01000002006"}).json()

    refreshed = client.post("/auth/refresh", headers=_headers(original["access_token"]))

    assert refreshed.status_code == 200, refreshed.text
    body = refreshed.json()
    assert body["role"] == "customer"
    assert body["account_id"] == str(account_id)
    assert body["access_token"] != original["access_token"]
    principal = auth_env.auth.authenticate(body["access_token"])
    assert principal is not None
    assert principal.account_id == account_id
    assert principal.role == "customer"


def test_refresh_requires_valid_unexpired_token(auth_env):
    client = auth_env.client
    _register_customer(client, "01000002007")
    issued = client.post("/auth/token", json={"phone_number": "01000002007"}).json()

    assert client.post("/auth/refresh").status_code == 401
    auth_env.clock.now = NOW.replace(year=2026, month=12, day=18, hour=12, minute=6)
    expired = client.post("/auth/refresh", headers=_headers(issued["access_token"]))
    assert expired.status_code == 401
    assert expired.json() == {"detail": "authentication required"}


def test_refresh_rejects_account_whose_stored_kind_changed(auth_env):
    client = auth_env.client
    account_id = _register_customer(client, "01000002008")
    token = client.post("/auth/token", json={"phone_number": "01000002008"}).json()["access_token"]
    with auth_env.sessions.begin() as session:
        session.execute(
            update(Account).where(Account.id == account_id).values(kind=AccountKind.PLATFORM)
        )

    response = client.post("/auth/refresh", headers=_headers(token))

    assert response.status_code == 401
    assert response.json() == {"detail": "invalid credentials"}


def test_staff_token_refresh_keeps_role_without_self_service_account(auth_env):
    client = auth_env.client
    staff_id = uuid4()
    token = auth_env.auth.issue(staff_id, "support")

    response = client.post("/auth/refresh", headers=_headers(token))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["account_id"] == str(staff_id)
    assert body["role"] == "support"
    principal = auth_env.auth.authenticate(body["access_token"])
    assert principal is not None
    assert principal.account_id == staff_id
    assert principal.role == "support"


def test_token_issuance_fails_closed_when_auth_is_not_configured():
    engine = _sqlite_engine()
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    application = create_app()

    def override():
        with sessions() as session:
            yield session

    application.dependency_overrides[get_session] = override
    try:
        with TestClient(application, raise_server_exceptions=False) as client:
            response = client.post("/auth/token", json={"phone_number": "01000002009"})
            assert response.status_code == 503
            assert response.json() == {"detail": "token issuance is not configured"}
    finally:
        application.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()
