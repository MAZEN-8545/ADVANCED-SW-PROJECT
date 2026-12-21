"""Admin Portal authentication, provisioning, authorization and read APIs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet.models import LedgerEntry, LedgerEntryType, Wallet
from app.admin.models import AdminAccount, AdminRole
from app.admin.service import (
    AdminUsernameExistsError,
    provision_admin,
)
from app.main import create_app
from app.payment_processing.config import PaymentRules
from app.payment_processing.contracts import PaymentPorts
from app.payment_processing.models import BillInquiry, Payment, RefundRequest
from app.payment_processing.service import PaymentService
from app.payment_processing.state import PaymentStatus
from app.shared.audit import AuditEntry, record_audit
from app.shared.auth import TokenAuth
from app.shared.db import Base, get_session
from scripts import create_admin

SECRET = "admin-portal-test-secret-that-is-at-least-32-characters"
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
PASSWORD = "CorrectHorse1!"


class UnusedPort:
    def __getattr__(self, name):
        raise AssertionError(f"port {name} should not be called")


class EmptyNotifications(UnusedPort):
    def history(self, _session, _reference):
        return []


class EmptyWalletHistory(UnusedPort):
    def history(self, _session, _reference):
        return []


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
    clock = SimpleNamespace(now=NOW)
    auth = TokenAuth(SECRET, ttl_seconds=300, clock=lambda: clock.now)
    ports = PaymentPorts(
        auth=auth,
        catalog=UnusedPort(),
        wallet=EmptyWalletHistory(),
        fraud=UnusedPort(),
        fees=UnusedPort(),
        billers=UnusedPort(),
        notifications=EmptyNotifications(),
    )
    service = PaymentService(sessions, ports, PaymentRules.load(), lambda: clock.now)
    application = create_app(auth=auth)
    application.state.payment_service = service

    def override():
        with sessions() as session:
            yield session

    application.dependency_overrides[get_session] = override
    with TestClient(application, raise_server_exceptions=False) as client:
        yield SimpleNamespace(client=client, sessions=sessions, auth=auth, clock=clock)
    application.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _provision(sessions, username="local.admin", password=PASSWORD, role=AdminRole.ADMIN):
    with sessions.begin() as session:
        account, created = provision_admin(
            session,
            username=username,
            display_name="Local Admin" if role is AdminRole.ADMIN else "Support Desk",
            password=password,
            role=role,
        )
        assert created
        return account.id


def _login(client, sessions, username="local.admin", password=PASSWORD, role=AdminRole.ADMIN):
    _provision(sessions, username=username, password=password, role=role)
    response = client.post(
        "/auth/admin/token", json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _register_customer(client, phone="01000003001", name="Admin Test Customer"):
    response = client.post(
        "/accounts/customers",
        json={"phone_number": phone, "password": PASSWORD, "display_name": name},
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


def _seed_payment(
    sessions,
    payer_id,
    *,
    status=PaymentStatus.COMPLETED,
    biller_code="ELECTROCO",
    amount="350.00",
    fee="2.50",
    commission="1.00",
    updated_at=NOW,
    refund=None,
):
    reference = uuid4()
    inquiry_reference = uuid4()
    with sessions.begin() as session:
        session.add(
            BillInquiry(
                reference=inquiry_reference,
                payer_id=payer_id,
                service_id="electroco-prepaid",
                biller_code=biller_code,
                customer_identifier="12345678",
                fields={"meter_number": "12345678"},
                customer_sets_amount=False,
                amount=Decimal(amount),
                fee=Decimal(fee),
                commission=Decimal(commission),
                expires_at=NOW + timedelta(minutes=10),
            )
        )
        session.add(
            Payment(
                reference=reference,
                payer_id=payer_id,
                inquiry_reference=inquiry_reference,
                idempotency_key=f"key-{reference}",
                biller_code=biller_code,
                biller_reference=f"bill-{reference}",
                amount=Decimal(amount),
                fee=Decimal(fee),
                commission=Decimal(commission),
                status=status,
                reason="seeded",
                created_at=NOW - timedelta(hours=1),
                updated_at=updated_at,
                query_attempts=0,
            )
        )
        if refund is not None:
            approved = refund == "approved"
            session.add(
                RefundRequest(
                    reference=reference,
                    reason="customer requested refund",
                    requested_at=NOW - timedelta(minutes=30),
                    approved_at=NOW - timedelta(minutes=5) if approved else None,
                    approved_by=uuid4() if approved else None,
                    refunded_amount=Decimal(amount) + Decimal(fee) if approved else None,
                )
            )
        record_audit(
            session,
            actor_id=payer_id,
            actor_role="customer",
            action="PAYMENT_COMPLETED",
            reason="seeded",
            object_type="payment",
            object_id=reference,
            details={"status": status.value},
            occurred_at=updated_at,
        )
    return reference


def test_no_public_admin_registration_and_admin_password_is_hashed(admin_env):
    client, sessions = admin_env.client, admin_env.sessions
    assert client.post("/auth/admin/register", json={}).status_code == 404
    assert (
        client.post(
            "/accounts/admin",
            json={"username": "x", "password": PASSWORD, "display_name": "X"},
        ).status_code
        in {404, 405}
    )

    account_id = _provision(sessions)
    with sessions() as session:
        account = session.get(AdminAccount, account_id)
        assert account is not None
        assert account.password_hash != PASSWORD
        assert account.password_hash.startswith("pbkdf2_sha256$")
        assert PASSWORD not in account.password_hash
        assert session.scalar(select(AdminAccount).where(AdminAccount.username == "local.admin"))


def test_admin_login_me_wrong_password_and_role_derivation(admin_env):
    client, sessions = admin_env.client, admin_env.sessions
    _provision(sessions, username="Desk.Admin")

    wrong = client.post(
        "/auth/admin/token", json={"username": "desk.admin", "password": "WrongPassword1!"}
    )
    assert wrong.status_code == 401
    assert wrong.json() == {"detail": "invalid credentials"}

    issued = client.post(
        "/auth/admin/token", json={"username": "DESK.ADMIN", "password": PASSWORD}
    )
    assert issued.status_code == 200, issued.text
    body = issued.json()
    assert body["role"] == "admin"
    assert body["username"] == "desk.admin"
    assert body["display_name"] == "Local Admin"
    assert body["expires_in"] == 300
    principal = admin_env.auth.authenticate(body["access_token"])
    assert principal is not None
    assert principal.role == "admin"
    assert principal.account_id == UUID(body["account_id"])

    me = client.get("/auth/admin/me", headers=_headers(body["access_token"]))
    assert me.status_code == 200
    assert me.json()["username"] == "desk.admin"
    assert me.json()["role"] == "admin"
    assert me.json()["active"] is True
    with sessions() as session:
        account = session.get(AdminAccount, UUID(body["account_id"]))
        assert account.last_login_at is not None
        assert session.scalar(
            select(AuditEntry).where(AuditEntry.action == "ADMIN_LOGIN")
        ) is not None


def test_customer_and_unauthenticated_callers_cannot_use_admin_portal(admin_env):
    client, sessions, auth = admin_env.client, admin_env.sessions, admin_env.auth
    customer_id = _register_customer(client)
    customer = client.post(
        "/auth/token", json={"phone_number": "01000003001", "password": PASSWORD}
    ).json()
    assert customer["role"] == "customer"
    admin = _login(client, sessions)

    admin_paths = [
        ("get", "/api/admin/overview"),
        ("get", "/api/admin/stats/daily"),
        ("get", "/api/admin/customers"),
        ("get", "/api/admin/agents"),
        ("get", "/api/admin/payments"),
        ("get", f"/api/admin/payments/{uuid4()}"),
        ("get", "/api/admin/refunds"),
        ("get", "/api/admin/audit"),
        ("get", "/api/admin/catalog/billers"),
    ]
    for method, path in admin_paths:
        unauthenticated = getattr(client, method)(path)
        assert unauthenticated.status_code == 401, path
        assert unauthenticated.json() == {"detail": "authentication required"}
        forged = getattr(client, method)(path, headers=_headers(auth.issue(uuid4(), "customer")))
        assert forged.status_code == 403, path
        assert forged.json() == {"detail": "admin role required"}

    customer_admin_token = auth.issue(customer_id, "admin")  # not a real signed role
    # A token minted with the wrong role is still rejected by /auth/admin/me because no
    # provisioned admin account exists for that customer id.
    assert (
        client.get("/auth/admin/me", headers=_headers(customer_admin_token)).status_code == 404
    )
    # Customer credentials cannot be replayed as staff credentials.
    assert (
        client.post(
            "/auth/admin/token", json={"username": "01000003001", "password": PASSWORD}
        ).status_code
        == 401
    )

    # An admin token can read admin APIs but cannot use support-only routes.
    assert (
        client.get("/api/admin/overview", headers=_headers(admin["access_token"])).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/support/payments/{uuid4()}",
            headers=_headers(admin["access_token"]),
        ).status_code
        == 403
    )


def test_support_account_uses_support_routes_but_not_admin_routes(admin_env):
    client, sessions = admin_env.client, admin_env.sessions
    support = _login(client, sessions, username="support.desk", role=AdminRole.SUPPORT)
    assert support["role"] == "support"
    customer_id = _register_customer(client)
    reference = _seed_payment(sessions, customer_id, refund="pending")

    assert (
        client.get("/api/admin/overview", headers=_headers(support["access_token"])).status_code
        == 403
    )
    detail = client.get(
        f"/api/support/payments/{reference}", headers=_headers(support["access_token"])
    )
    assert detail.status_code == 200, detail.text
    queue = client.get(
        "/api/support/refunds?status=pending",
        headers=_headers(support["access_token"]),
    )
    assert queue.status_code == 200, queue.text
    assert queue.json()["total"] == 1
    admin = _login(client, sessions, username="admin.checker")
    assert (
        client.get(
            "/api/support/refunds", headers=_headers(admin["access_token"])
        ).status_code
        == 403
    )
    # Support tokens cannot use the admin-only customer/overview routes either.
    assert (
        client.get(
            "/api/admin/customers", headers=_headers(support["access_token"])
        ).status_code
        == 403
    )


def test_disabled_admin_cannot_login_and_refresh_rejects_inactive_account(admin_env):
    client, sessions = admin_env.client, admin_env.sessions
    account_id = _provision(sessions, username="disabled.admin")
    issued = _login(client, sessions, username="other.admin")
    with sessions.begin() as session:
        account = session.get(AdminAccount, account_id)
        account.active = False
    wrong = client.post(
        "/auth/admin/token", json={"username": "disabled.admin", "password": PASSWORD}
    )
    assert wrong.status_code == 401
    assert issued["role"] == "admin"
    assert client.post("/auth/refresh", headers=_headers(issued["access_token"])).status_code == 200

    # Deactivating an account invalidates refresh for that account.
    with sessions.begin() as session:
        account = session.get(AdminAccount, UUID(issued["account_id"]))
        account.active = False
    assert (
        client.post("/auth/refresh", headers=_headers(issued["access_token"])).status_code == 401
    )


def test_admin_overview_matches_database_and_refund_reversals(admin_env):
    client, sessions = admin_env.client, admin_env.sessions
    admin = _login(client, sessions)
    headers = _headers(admin["access_token"])
    customer_id = _register_customer(client)
    agent_response = client.post(
        "/accounts/agents",
        headers=headers,
        json={
            "phone_number": "01100003002",
            "password": PASSWORD,
            "display_name": "Agent Shop",
            "terminal_code": "ADMIN-AGENT-1",
            "shop_name": "Shop",
            "shop_address": "Street",
        },
    )
    assert agent_response.status_code == 201, agent_response.text

    _seed_payment(
        sessions,
        customer_id,
        amount="350.00",
        fee="2.50",
        commission="1.00",
        refund="pending",
    )
    _seed_payment(sessions, customer_id, amount="100.00", fee="1.50", commission="0.60")
    _seed_payment(
        sessions,
        customer_id,
        amount="200.00",
        fee="2.00",
        commission="0.80",
        refund="approved",
    )
    _seed_payment(
        sessions,
        customer_id,
        status=PaymentStatus.FAILED,
        amount="50.00",
        fee="0.00",
        commission="0.00",
    )
    _seed_payment(
        sessions,
        customer_id,
        status=PaymentStatus.REFUNDED,
        amount="30.00",
        fee="0.00",
        commission="0.00",
    )
    _seed_payment(
        sessions,
        customer_id,
        status=PaymentStatus.REJECTED,
        amount="20.00",
        fee="0.00",
        commission="0.00",
    )

    response = client.get("/api/admin/overview", headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {
        "total_customers": 1,
        "total_agents": 1,
        "total_payments": 6,
        "successful_payments": 3,
        "failed_payments": 2,
        "refunded_payments": 1,
        "pending_payments": 0,
        "refunds_pending": 1,
        "refunds_approved": 1,
        "total_transaction_value": "650.00",
        "fees_earned": "4.00",
        "commissions_paid": "1.60",
    }

    stats = client.get("/api/admin/stats/daily?days=2", headers=headers)
    assert stats.status_code == 200, stats.text
    rows = stats.json()
    assert len(rows) == 2
    assert rows[-1]["day"] == "2026-12-18"
    assert rows[-1]["payments_count"] == 3
    assert rows[-1]["payments_value"] == "650.00"
    assert rows[-1]["fees_earned"] == "4.00"


def test_admin_customer_agent_payment_refund_audit_and_catalog_management(admin_env):
    client, sessions = admin_env.client, admin_env.sessions
    admin = _login(client, sessions)
    headers = _headers(admin["access_token"])
    customer_id = _register_customer(client, phone="01000003003", name="Mona Customer")
    _register_customer(client, phone="01500003004", name="Second Customer")
    with sessions.begin() as session:
        wallet = session.scalar(select(Wallet).where(Wallet.account_id == customer_id))
        session.add(
            LedgerEntry(
                wallet_id=wallet.id,
                type=LedgerEntryType.TOP_UP,
                available_delta=Decimal("125.50"),
                held_delta=Decimal("0.00"),
                reference="seed-topup",
                description="Seed top-up",
            )
        )
    agent = client.post(
        "/accounts/agents",
        headers=headers,
        json={
            "phone_number": "01200003005",
            "password": PASSWORD,
            "display_name": "Corner Agent",
            "terminal_code": "ADMIN-AGENT-2",
            "shop_name": "Corner Shop",
            "shop_address": "2 Market Street",
        },
    )
    assert agent.status_code == 201, agent.text
    agent_id = agent.json()["id"]

    blocked = client.post(
        f"/accounts/{customer_id}/block",
        headers=headers,
        json={"reason": "review needed"},
    )
    assert blocked.status_code == 200, blocked.text

    customers = client.get("/api/admin/customers?search=Mona&limit=1&offset=0", headers=headers)
    assert customers.status_code == 200, customers.text
    page = customers.json()
    assert page["total"] == 1
    assert page["items"][0]["display_name"] == "Mona Customer"
    assert page["items"][0]["status"] == "BLOCKED"
    assert page["items"][0]["wallet_available"] == "125.50"
    assert page["items"][0]["wallet_held"] == "0.00"
    assert page["items"][0]["kind"] == "CUSTOMER"
    assert client.get("/api/admin/customers?status=BLOCKED", headers=headers).json()["total"] == 1
    assert client.get("/api/admin/customers?status=ACTIVE", headers=headers).json()["total"] == 1

    agents = client.get("/api/admin/agents?search=Corner", headers=headers)
    assert agents.status_code == 200, agents.text
    assert agents.json()["total"] == 1
    assert agents.json()["items"][0]["id"] == agent_id
    assert agents.json()["items"][0]["terminal_code"] == "ADMIN-AGENT-2"
    assert agents.json()["items"][0]["shop_name"] == "Corner Shop"

    reference = _seed_payment(
        sessions,
        customer_id,
        biller_code="AQUACO",
        amount="240.00",
        fee="2.50",
        commission="0.00",
        refund="pending",
    )
    failed_reference = _seed_payment(
        sessions,
        customer_id,
        status=PaymentStatus.FAILED,
        biller_code="ELECTROCO",
    )
    payments = client.get(
        "/api/admin/payments?search=AQUACO&status=Completed&limit=10&offset=0",
        headers=headers,
    )
    assert payments.status_code == 200, payments.text
    assert payments.json()["total"] == 1
    item = payments.json()["items"][0]
    assert item["reference"] == str(reference)
    assert item["payer_name"] == "Mona Customer"
    assert item["total"] == "242.50"
    assert item["refund_requested"] is True
    assert item["refund_approved"] is False
    assert (
        client.get("/api/admin/payments?search=ELECTROCO&status=Failed", headers=headers).json()[
            "items"
        ][0]["reference"]
        == str(failed_reference)
    )

    detail = client.get(f"/api/admin/payments/{reference}", headers=headers)
    assert detail.status_code == 200, detail.text
    detail_body = detail.json()
    assert detail_body["payment"]["reference"] == str(reference)
    assert detail_body["refund"]["reason"] == "customer requested refund"
    assert detail_body["events"] == []
    assert detail_body["audit"] != []

    pending_refunds = client.get("/api/admin/refunds?status=pending", headers=headers)
    assert pending_refunds.status_code == 200, pending_refunds.text
    assert pending_refunds.json()["total"] == 1
    assert pending_refunds.json()["items"][0]["reference"] == str(reference)
    assert client.get("/api/admin/refunds?status=approved", headers=headers).json()["total"] == 0

    audit = client.get("/api/admin/audit?search=ACCOUNT_BLOCKED", headers=headers)
    assert audit.status_code == 200, audit.text
    assert audit.json()["total"] >= 1
    assert any(
        entry["action"] == "ACCOUNT_BLOCKED" for entry in audit.json()["items"]
    )

    catalog = client.get("/api/admin/catalog/billers", headers=headers)
    assert catalog.status_code == 200
    created_biller = client.post(
        "/catalog/billers",
        headers=headers,
        json={
            "code": "GASCO",
            "name": "GasCo",
            "category": "WATER",
            "integration_style": "REST_SYNC",
        },
    )
    assert created_biller.status_code == 201, created_biller.text
    service = client.post(
        "/catalog/billers/GASCO/services",
        headers=headers,
        json={
            "public_id": "gasco-prepaid",
            "name": "Gas prepaid",
            "identifier_field": "meter_number",
            "min_amount": "10.00",
            "max_amount": "500.00",
            "customer_sets_amount": False,
        },
    )
    assert service.status_code == 201, service.text
    field = client.post(
        "/catalog/services/gasco-prepaid/fields",
        headers=headers,
        json={
            "name": "meter_number",
            "label": "Meter number",
            "display_order": 1,
            "is_required": True,
            "validation_pattern": "^[0-9]{8}$",
        },
    )
    assert field.status_code == 201, field.text
    deactivated = client.put(
        "/catalog/billers/GASCO/active", headers=headers, json={"active": False}
    )
    assert deactivated.status_code == 200, deactivated.text
    refreshed = client.get("/api/admin/catalog/billers", headers=headers)
    gasco = next(b for b in refreshed.json()["billers"] if b["code"] == "GASCO")
    assert gasco["active"] is False
    assert gasco["services"][0]["public_id"] == "gasco-prepaid"
    assert gasco["services"][0]["input_fields"][0]["name"] == "meter_number"


def test_provisioning_service_and_cli_never_reject_duplicates_silently(
    admin_env, monkeypatch, capsys
):
    sessions = admin_env.sessions
    with sessions.begin() as session:
        account, created = provision_admin(
            session,
            username="Operator.One",
            password=PASSWORD,
            display_name="Operator One",
        )
        assert created is True
        assert account.username == "operator.one"
        with pytest.raises(AdminUsernameExistsError):
            provision_admin(session, username="operator.one", password=PASSWORD)

    # CLI path uses the same service; patch SessionLocal to the test database.
    monkeypatch.setattr(create_admin, "SessionLocal", sessions)
    monkeypatch.setenv("TEST_ADMIN_PASS", "AnotherHorse2!")
    code = create_admin.main(
        [
            "--username",
            "cli.admin",
            "--display-name",
            "CLI Admin",
            "--password-env",
            "TEST_ADMIN_PASS",
        ]
    )
    assert code == 0
    output = capsys.readouterr().out
    assert "cli.admin" in output
    assert "AnotherHorse2!" not in output
    with sessions() as session:
        account = session.scalar(select(AdminAccount).where(AdminAccount.username == "cli.admin"))
        assert account is not None
        assert account.role is AdminRole.ADMIN
        assert account.password_hash != "AnotherHorse2!"

    duplicate = create_admin.main(
        [
            "--username",
            "cli.admin",
            "--password-env",
            "TEST_ADMIN_PASS",
        ]
    )
    assert duplicate == 2
    failed = create_admin.main(
        ["--username", "cli.admin", "--password-env", "TEST_ADMIN_PASS", "--update"]
    )
    assert failed == 0
