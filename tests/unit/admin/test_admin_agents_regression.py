"""Regression coverage for fresh admin provisioning and Agents access."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.admin.models import AdminAccount, AdminRole
from app.main import create_app
from app.shared.auth import TokenAuth
from app.shared.db import Base, get_session
from scripts import create_admin

SECRET = "admin-regression-test-secret-at-least-32-characters"
PASSWORD = "CorrectHorse1!"

AGENT_PAYLOAD = {
    "phone_number": "01112345678",
    "password": PASSWORD,
    "display_name": "Agents Regression Shop",
    "terminal_code": "AGENTS-REG-1",
    "shop_name": "Regression Shop",
    "shop_address": "Cairo",
}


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
def admin_env():
    engine = _sqlite_engine()
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    auth = TokenAuth(SECRET, ttl_seconds=300)
    application = create_app(auth=auth)

    def override():
        with sessions() as session:
            yield session

    application.dependency_overrides[get_session] = override
    with TestClient(application, raise_server_exceptions=False) as client:
        yield SimpleNamespace(client=client, sessions=sessions, auth=auth)
    application.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_create_admin_script_defaults_to_admin_account_with_agents_access(
    admin_env, monkeypatch
):
    monkeypatch.setattr(create_admin, "SessionLocal", admin_env.sessions)
    monkeypatch.setenv("TEST_ADMIN_PASSWORD", PASSWORD)

    code = create_admin.main(
        ["--display-name", "Fresh Admin", "--password-env", "TEST_ADMIN_PASSWORD"]
    )

    assert code == 0
    with admin_env.sessions() as session:
        account = session.scalar(select(AdminAccount).where(AdminAccount.username == "admin"))
        assert account is not None
        assert account.role is AdminRole.ADMIN
        assert account.display_name == "Fresh Admin"

    client = admin_env.client
    login = client.post("/auth/admin/token", json={"username": "admin", "password": PASSWORD})
    assert login.status_code == 200, login.text
    body = login.json()
    assert body["role"] == "admin"
    assert body["username"] == "admin"
    headers = _headers(body["access_token"])

    me = client.get("/auth/admin/me", headers=headers)
    assert me.status_code == 200, me.text
    assert me.json()["role"] == "admin"

    agents = client.get("/api/admin/agents", headers=headers)
    assert agents.status_code == 200, agents.text
    assert agents.json()["total"] == 0

    created = client.post("/accounts/agents", headers=headers, json=AGENT_PAYLOAD)
    assert created.status_code == 201, created.text
    assert created.json()["display_name"] == "Agents Regression Shop"

    refreshed = client.get("/api/admin/agents", headers=headers)
    assert refreshed.status_code == 200, refreshed.text
    assert [item["display_name"] for item in refreshed.json()["items"]] == [
        "Agents Regression Shop"
    ]

    support_queue = client.get("/api/support/refunds", headers=headers)
    assert support_queue.status_code == 403
    assert support_queue.json() == {"detail": "support role required"}


def test_support_account_remains_restricted_to_support_refund_queue(
    admin_env, monkeypatch
):
    monkeypatch.setattr(create_admin, "SessionLocal", admin_env.sessions)
    monkeypatch.setenv("TEST_SUPPORT_PASSWORD", PASSWORD)

    code = create_admin.main(
        [
            "--username",
            "support.regression",
            "--role",
            "support",
            "--password-env",
            "TEST_SUPPORT_PASSWORD",
        ]
    )

    assert code == 0
    client = admin_env.client
    login = client.post(
        "/auth/admin/token", json={"username": "support.regression", "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    body = login.json()
    assert body["role"] == "support"
    headers = _headers(body["access_token"])

    queue = client.get("/api/support/refunds", headers=headers)
    assert queue.status_code == 200, queue.text

    agents = client.get("/api/admin/agents", headers=headers)
    assert agents.status_code == 403
    assert agents.json() == {"detail": "admin role required"}

    create_agent = client.post("/accounts/agents", headers=headers, json=AGENT_PAYLOAD)
    assert create_agent.status_code == 403
    assert create_agent.json() == {"detail": "admin role required"}
