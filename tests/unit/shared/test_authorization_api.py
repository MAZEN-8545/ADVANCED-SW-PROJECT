"""Centralized authorization contracts across the owned PayLink HTTP APIs."""

import secrets
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet import models as wallet_models  # noqa: F401
from app.accounts_wallet.models import Account, LedgerEntry, Wallet, WalletTopUp
from app.biller_catalog import models as catalog_models  # noqa: F401
from app.biller_catalog.models import Biller
from app.main import create_app
from app.payment_processing import models as payment_models  # noqa: F401
from app.payment_processing.config import PaymentRules
from app.payment_processing.contracts import PaymentPorts
from app.payment_processing.models import BillInquiry, Payment
from app.payment_processing.service import PaymentService
from app.payment_processing.state import PaymentStatus
from app.shared import audit as audit_models  # noqa: F401
from app.shared.audit import AuditEntry
from app.shared.auth import TokenAuth, build_auth
from app.shared.config import get_settings
from app.shared.db import Base, get_session

SECRET = secrets.token_urlsafe(48)
OTHER_SECRET = secrets.token_urlsafe(48)
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


class UnusedPort:
    def __getattr__(self, name):
        raise AssertionError(f"port {name} should not be called by this authorization test")


class NotificationStub(UnusedPort):
    def history(self, _session, _reference):
        return []


class WalletStub(UnusedPort):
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
def api_env():
    engine = _sqlite_engine()
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    clock = SimpleNamespace(now=NOW)
    auth = TokenAuth(SECRET, ttl_seconds=300, clock=lambda: clock.now)
    ports = PaymentPorts(
        auth=auth,
        catalog=UnusedPort(),
        wallet=WalletStub(),
        fraud=UnusedPort(),
        fees=UnusedPort(),
        billers=UnusedPort(),
        notifications=NotificationStub(),
    )
    service = PaymentService(sessions, ports, PaymentRules.load(), lambda: clock.now)
    application = create_app(auth=auth)
    application.state.payment_service = service

    def override():
        with sessions() as session:
            yield session

    application.dependency_overrides[get_session] = override
    with TestClient(application, raise_server_exceptions=False) as client:
        yield SimpleNamespace(
            client=client,
            sessions=sessions,
            auth=auth,
            clock=clock,
            application=application,
        )
    application.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


def _issue(auth, account_id, role):
    return auth.issue(account_id, role)


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _register_customer(client, phone, name="Test Customer", password="CorrectHorse1!"):
    response = client.post(
        "/accounts/customers",
        json={"phone_number": phone, "password": password, "display_name": name},
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


def _agent_payload(phone="01100000999", terminal="HC4-AGENT"):
    return {
        "phone_number": phone,
        "password": "CorrectHorse1!",
        "display_name": "Shop Owner",
        "terminal_code": terminal,
        "shop_name": "Corner Shop",
        "shop_address": "1 Market Street",
    }


def _create_agent(client, auth, admin_id, phone, terminal):
    response = client.post(
        "/accounts/agents",
        headers=_headers(_issue(auth, admin_id, "admin")),
        json=_agent_payload(phone, terminal),
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


def _seed_catalog(client, auth, admin_id):
    headers = _headers(_issue(auth, admin_id, "admin"))
    biller = client.post(
        "/catalog/billers",
        headers=headers,
        json={
            "code": "ELECTROCO",
            "name": "ElectroCo",
            "category": "ELECTRICITY",
            "integration_style": "REST_SYNC",
        },
    )
    assert biller.status_code == 201, biller.text
    service = client.post(
        "/catalog/billers/ELECTROCO/services",
        headers=headers,
        json={
            "public_id": "electroco-prepaid",
            "name": "Prepaid electricity",
            "identifier_field": "meter_number",
            "min_amount": "5.00",
            "max_amount": "10000.00",
            "customer_sets_amount": False,
        },
    )
    assert service.status_code == 201, service.text
    field = client.post(
        "/catalog/services/electroco-prepaid/fields",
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


def _seed_payment(sessions, payer_id, clock):
    reference = uuid4()
    inquiry_reference = uuid4()
    with sessions.begin() as session:
        session.add(
            BillInquiry(
                reference=inquiry_reference,
                payer_id=payer_id,
                service_id="electroco-prepaid",
                biller_code="ELECTROCO",
                customer_identifier="12345678",
                fields={"meter_number": "12345678"},
                customer_sets_amount=False,
                amount=Decimal("350.00"),
                fee=Decimal("2.50"),
                commission=Decimal("0.00"),
                expires_at=clock.now + timedelta(minutes=10),
            )
        )
        session.add(
            Payment(
                reference=reference,
                payer_id=payer_id,
                inquiry_reference=inquiry_reference,
                idempotency_key=f"key-{reference}",
                biller_code="ELECTROCO",
                biller_reference="bill-1",
                amount=Decimal("350.00"),
                fee=Decimal("2.50"),
                commission=Decimal("0.00"),
                status=PaymentStatus.COMPLETED,
                reason="biller confirmed",
                created_at=clock.now,
                updated_at=clock.now,
                query_attempts=0,
            )
        )
    return reference


def test_public_routes_work_without_credentials_even_when_auth_is_configured(api_env):
    client = api_env.client
    bogus = _headers("not-a-real-token")

    assert client.get("/health").status_code == 200
    assert client.get("/catalog/billers").status_code == 200
    registered = client.post(
        "/accounts/customers",
        headers=bogus,
        json={
            "phone_number": "01000001001",
            "password": "CorrectHorse1!",
            "display_name": "Public Customer",
        },
    )
    assert registered.status_code == 201
    assert client.get("/catalog/billers", headers=bogus).json() == []


def test_missing_auth_port_fails_closed_only_on_protected_routes(monkeypatch):
    monkeypatch.delenv("AUTH_TOKEN_SECRET", raising=False)
    monkeypatch.delenv("AUTH_TOKEN_TTL_SECONDS", raising=False)
    get_settings.cache_clear()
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
            assert client.get("/catalog/billers").status_code == 200
            assert (
                client.post(
                    "/accounts/customers",
                    json={
                        "phone_number": "01000001002",
                        "password": "CorrectHorse1!",
                        "display_name": "Public Customer",
                    },
                ).status_code
                == 201
            )
            protected = [
                ("get", "/accounts/me", None),
                ("get", "/wallet/balance", None),
                ("post", "/catalog/billers", {"code": "X"}),
                ("get", "/api/admin/daily-totals", None),
            ]
            for method, path, body in protected:
                kwargs = {"headers": {"Authorization": "Bearer anything"}}
                if body is not None:
                    kwargs["json"] = body
                response = getattr(client, method)(path, **kwargs)
                assert response.status_code == 503
                assert response.json() == {"detail": "authentication is not configured"}
    finally:
        application.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()
        get_settings.cache_clear()


def test_create_app_builds_provider_from_environment_and_explicit_auth_wins(monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN_SECRET", SECRET)
    monkeypatch.setenv("AUTH_TOKEN_TTL_SECONDS", "120")
    get_settings.cache_clear()
    engine = _sqlite_engine()
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    application = create_app()
    try:
        assert isinstance(application.state.auth, TokenAuth)
        assert application.state.auth.ttl_seconds == 120

        def override():
            with sessions() as session:
                yield session

        application.dependency_overrides[get_session] = override
        with TestClient(application) as client:
            registered = client.post(
                "/accounts/customers",
                json={
                    "phone_number": "01000001003",
                    "password": "CorrectHorse1!",
                    "display_name": "Env Customer",
                },
            )
            account_id = UUID(registered.json()["id"])
            token = application.state.auth.issue(account_id, "customer")
            me = client.get("/accounts/me", headers=_headers(token))
            assert me.status_code == 200
            assert me.json()["id"] == str(account_id)

        explicit = TokenAuth(OTHER_SECRET, ttl_seconds=60)
        other_application = create_app(auth=explicit)
        assert other_application.state.auth is explicit
        assert isinstance(build_auth(get_settings()), TokenAuth)

        monkeypatch.setenv("AUTH_TOKEN_SECRET", "too-short")
        get_settings.cache_clear()
        with pytest.raises(ValueError, match="secret"):
            create_app()
    finally:
        application.dependency_overrides.clear()
        Base.metadata.drop_all(engine)
        engine.dispose()
        monkeypatch.delenv("AUTH_TOKEN_SECRET", raising=False)
        monkeypatch.delenv("AUTH_TOKEN_TTL_SECONDS", raising=False)
        get_settings.cache_clear()


def test_protected_routes_reject_bad_tokens_consistently_without_side_effects(api_env):
    client = api_env.client
    account_id = uuid4()
    valid = api_env.auth.issue(account_id, "customer")
    expired = api_env.auth.issue(
        account_id,
        "customer",
        now=api_env.clock.now - timedelta(hours=2),
        ttl_seconds=60,
    )
    foreign = TokenAuth(OTHER_SECRET, ttl_seconds=300).issue(account_id, "admin")
    tampered = valid[:-1] + ("A" if valid[-1] != "A" else "B")
    bad_headers = [
        {},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer malformed"},
        {"Authorization": f"Bearer {expired}"},
        {"Authorization": f"Bearer {tampered}"},
        {"Authorization": f"Bearer {foreign}"},
    ]
    requests = [
        ("get", "/accounts/me", None),
        ("get", "/wallet/balance", None),
        (
            "post",
            "/wallet/top-ups/card",
            {"amount": "10.00", "card_token": "ok-test"},
        ),
        (
            "post",
            "/catalog/billers",
            {
                "code": "NOAUTH",
                "name": "No Auth",
                "category": "ELECTRICITY",
                "integration_style": "REST_SYNC",
            },
        ),
        (
            "post",
            "/api/payments/inquiries",
            {"service_id": "electroco-prepaid", "fields": {"meter_number": "12345678"}},
        ),
        ("post", "/api/payments", {"inquiry_reference": str(uuid4())}),
        ("get", f"/api/support/payments/{uuid4()}", None),
        ("get", "/api/admin/daily-totals", None),
    ]
    for method, path, body in requests:
        for headers in bad_headers:
            request_headers = dict(headers)
            if path in {"/wallet/top-ups/card", "/api/payments"}:
                request_headers["Idempotency-Key"] = f"bad-{uuid4()}"
            kwargs = {"headers": request_headers}
            if body is not None:
                kwargs["json"] = body
            response = getattr(client, method)(path, **kwargs)
            assert response.status_code == 401, (method, path, headers, response.text)
            assert response.json() == {"detail": "authentication required"}
            assert response.headers.get("www-authenticate") == "Bearer"

    with api_env.sessions() as session:
        for model in (Account, WalletTopUp, Biller, Payment):
            assert session.scalar(select(func.count()).select_from(model)) == 0


def test_payer_routes_allow_customer_and_agent_and_reject_staff_roles(api_env):
    client, auth, sessions = api_env.client, api_env.auth, api_env.sessions
    customer_id = _register_customer(client, "01000001004")
    agent_id = _create_agent(client, auth, uuid4(), "01100001004", "HC4-API-1")
    tokens = {
        "customer": _issue(auth, customer_id, "customer"),
        "agent": _issue(auth, agent_id, "agent"),
        "support": _issue(auth, uuid4(), "support"),
        "admin": _issue(auth, uuid4(), "admin"),
    }
    payer_routes = [
        ("get", "/wallet/balance", None),
        ("get", "/wallet/transactions", None),
        (
            "post",
            "/wallet/top-ups/card",
            {"amount": "10.00", "card_token": "ok-api"},
        ),
        (
            "post",
            "/api/payments/inquiries",
            {"service_id": "electroco-prepaid", "fields": {"meter_number": "12345678"}},
        ),
    ]
    for role in ("support", "admin"):
        for index, (method, path, body) in enumerate(payer_routes):
            headers = {**_headers(tokens[role]), "Idempotency-Key": f"denied-{role}-{index}"}
            kwargs = {"headers": headers}
            if body is not None:
                kwargs["json"] = body
            response = getattr(client, method)(path, **kwargs)
            assert response.status_code == 403, (role, path, response.text)
            assert response.json() == {"detail": "payer role required"}

    for role in ("customer", "agent"):
        assert client.get("/wallet/balance", headers=_headers(tokens[role])).status_code == 200
        assert client.get("/wallet/transactions", headers=_headers(tokens[role])).status_code == 200
        top_up = client.post(
            "/wallet/top-ups/card",
            headers={**_headers(tokens[role]), "Idempotency-Key": f"allowed-{role}"},
            json={"amount": "10.00", "card_token": "ok-api"},
        )
        assert top_up.status_code == 201, top_up.text

    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 2
        customer_wallet = session.scalar(select(Wallet).where(Wallet.account_id == customer_id))
        agent_wallet = session.scalar(select(Wallet).where(Wallet.account_id == agent_id))
        assert customer_wallet is not None and agent_wallet is not None
        assert customer_wallet.id != agent_wallet.id


def test_customer_only_and_agent_only_routes_enforce_roles(api_env):
    client, auth = api_env.client, api_env.auth
    customer_id = _register_customer(client, "01000001005")
    agent_id = _create_agent(client, auth, uuid4(), "01100001005", "HC4-API-2")
    tokens = {
        "customer": _issue(auth, customer_id, "customer"),
        "agent": _issue(auth, agent_id, "agent"),
        "support": _issue(auth, uuid4(), "support"),
        "admin": _issue(auth, uuid4(), "admin"),
    }

    verification = {"simulated_outcome": "rejected"}
    for role in ("agent", "support", "admin"):
        response = client.post(
            "/accounts/me/verification-requests",
            headers=_headers(tokens[role]),
            json=verification,
        )
        assert response.status_code == 403
        assert response.json() == {"detail": "customer role required"}
    allowed = client.post(
        "/accounts/me/verification-requests",
        headers=_headers(tokens["customer"]),
        json=verification,
    )
    assert allowed.status_code == 200
    assert allowed.json()["outcome"] == "rejected"

    agent_top_up = {
        "customer_phone_number": "01000001005",
        "amount": "10.00",
    }
    for role in ("customer", "support", "admin"):
        response = client.post(
            "/wallet/top-ups/agent",
            headers={**_headers(tokens[role]), "Idempotency-Key": f"agent-denied-{role}"},
            json=agent_top_up,
        )
        assert response.status_code == 403
        assert response.json() == {"detail": "agent role required"}
    insufficient = client.post(
        "/wallet/top-ups/agent",
        headers={**_headers(tokens["agent"]), "Idempotency-Key": "agent-allowed"},
        json=agent_top_up,
    )
    assert insufficient.status_code == 400

    kind_mismatch = client.post(
        "/accounts/me/verification-requests",
        headers=_headers(_issue(auth, agent_id, "customer")),
        json=verification,
    )
    assert kind_mismatch.status_code == 403
    assert kind_mismatch.json() == {"detail": "only customers can request verification upgrades"}


def test_admin_routes_enforce_admin_role_without_accepting_other_roles(api_env):
    client, auth = api_env.client, api_env.auth
    tokens = {
        role: _issue(auth, uuid4(), role) for role in ("customer", "agent", "support", "admin")
    }
    admin_requests = [
        ("post", "/accounts/agents", _agent_payload("01100001006", "HC4-API-3")),
        (
            "post",
            "/catalog/billers",
            {
                "code": "ELECTROCO",
                "name": "ElectroCo",
                "category": "ELECTRICITY",
                "integration_style": "REST_SYNC",
            },
        ),
        ("get", "/api/admin/daily-totals", None),
    ]
    for role in ("customer", "agent", "support"):
        for method, path, body in admin_requests:
            kwargs = {"headers": _headers(tokens[role])}
            if body is not None:
                kwargs["json"] = body
            response = getattr(client, method)(path, **kwargs)
            assert response.status_code == 403, (role, path, response.text)
            assert response.json() == {"detail": "admin role required"}

    for method, path, body in admin_requests:
        kwargs = {"headers": _headers(tokens["admin"])}
        if body is not None:
            kwargs["json"] = body
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code in {200, 201}, response.text


def test_support_routes_enforce_support_role_and_separate_admin(api_env):
    client, auth, sessions = api_env.client, api_env.auth, api_env.sessions
    customer_id = _register_customer(client, "01000001007")
    reference = _seed_payment(sessions, customer_id, api_env.clock)
    support_token = _issue(auth, uuid4(), "support")
    tokens = {role: _issue(auth, uuid4(), role) for role in ("customer", "agent", "admin")}
    detail_path = f"/api/support/payments/{reference}"
    audit_path = f"{detail_path}/audit"
    approve_path = f"{detail_path}/refund-approval"
    for token in tokens.values():
        assert client.get(detail_path, headers=_headers(token)).status_code == 403
        assert client.get(audit_path, headers=_headers(token)).status_code == 403
        response = client.post(approve_path, headers=_headers(token))
        assert response.status_code == 403
        assert response.json() == {"detail": "support role required"}

    assert client.get(detail_path, headers=_headers(support_token)).status_code == 200
    assert client.get(audit_path, headers=_headers(support_token)).status_code == 200
    missing_refund = client.post(approve_path, headers=_headers(support_token))
    assert missing_refund.status_code == 404
    assert missing_refund.json() == {"detail": "refund request not found"}


def test_staff_block_unblock_allow_support_and_admin_only(api_env):
    client, auth = api_env.client, api_env.auth
    customer_id = _register_customer(client, "01000001008")
    tokens = {
        role: _issue(auth, uuid4(), role) for role in ("customer", "agent", "support", "admin")
    }
    block_path = f"/accounts/{customer_id}/block"
    unblock_path = f"/accounts/{customer_id}/unblock"
    for role in ("customer", "agent"):
        response = client.post(
            block_path,
            headers=_headers(tokens[role]),
            json={"reason": "not allowed"},
        )
        assert response.status_code == 403
        assert response.json() == {"detail": "staff role required"}
        assert client.post(unblock_path, headers=_headers(tokens[role])).status_code == 403
    assert (
        client.post(
            block_path,
            headers=_headers(tokens["support"]),
            json={"reason": "suspected fraud"},
        ).status_code
        == 200
    )
    assert client.post(unblock_path, headers=_headers(tokens["admin"])).status_code == 200


def test_ownership_checks_and_principal_derived_identity(api_env):
    client, auth, sessions = api_env.client, api_env.auth, api_env.sessions
    first_id = _register_customer(client, "01000001009", "First Customer")
    second_id = _register_customer(client, "01000001010", "Second Customer")
    first_token = _issue(auth, first_id, "customer")
    second_token = _issue(auth, second_id, "customer")
    support_id = uuid4()
    support_token = _issue(auth, support_id, "support")
    admin_id = uuid4()
    admin_token = _issue(auth, admin_id, "admin")
    reference = _seed_payment(sessions, first_id, api_env.clock)
    forged = {"X-Account-Id": str(second_id), "X-Role": "admin"}

    me = client.get("/accounts/me", headers={**_headers(first_token), **forged})
    assert me.status_code == 200
    assert me.json()["id"] == str(first_id)
    assert client.get(f"/accounts/{first_id}", headers=_headers(first_token)).status_code == 200
    denied = client.get(f"/accounts/{second_id}", headers=_headers(first_token))
    assert denied.status_code == 403
    assert denied.json() == {"detail": "forbidden"}
    assert client.get(f"/accounts/{second_id}", headers=_headers(support_token)).status_code == 200
    assert client.get(f"/accounts/{second_id}", headers=_headers(admin_token)).status_code == 200
    unknown = client.get(f"/accounts/{uuid4()}", headers=_headers(support_token))
    assert unknown.status_code == 404
    assert unknown.json() == {"detail": "account not found"}

    own_payment = client.get(
        f"/api/payments/{reference}", headers={**_headers(first_token), **forged}
    )
    assert own_payment.status_code == 200
    assert own_payment.json()["reference"] == str(reference)
    other_payment = client.get(f"/api/payments/{reference}", headers=_headers(second_token))
    assert other_payment.status_code == 404
    assert other_payment.json() == {"detail": "payment not found"}
    assert (
        client.get(f"/api/payments/{reference}/events", headers=_headers(second_token))
    ).status_code == 404
    assert client.get("/api/payments", headers=_headers(second_token)).json() == []
    assert client.get("/api/payments", headers=_headers(first_token)).json()[0]["reference"] == str(
        reference
    )

    created = client.post(
        "/catalog/billers",
        headers={**_headers(admin_token), **forged},
        json={
            "code": "IDENTITY",
            "name": "Identity Co",
            "category": "WATER",
            "integration_style": "REST_SYNC",
        },
    )
    assert created.status_code == 201, created.text
    top_up = client.post(
        "/wallet/top-ups/card",
        headers={
            **_headers(first_token),
            **forged,
            "Idempotency-Key": "identity-top-up",
        },
        json={"amount": "25.00", "card_token": "ok-identity"},
    )
    assert top_up.status_code == 201, top_up.text
    blocked_actor = uuid4()
    block = client.post(
        f"/accounts/{second_id}/block",
        headers={**_headers(_issue(auth, blocked_actor, "support")), **forged},
        json={"reason": "identity check"},
    )
    assert block.status_code == 200, block.text

    with sessions() as session:
        biller = session.scalar(select(Biller).where(Biller.code == "IDENTITY"))
        entries = list(session.scalars(select(AuditEntry).order_by(AuditEntry.id)))
        by_action = {}
        for entry in entries:
            by_action.setdefault(entry.action, []).append(entry)
        assert biller is not None
        biller_entry = by_action["BILLER_CREATED"][-1]
        assert biller_entry.actor_id == admin_id
        assert biller_entry.actor_role == "admin"
        assert biller_entry.object_id == str(biller.id)
        top_up_entry = by_action["WALLET_TOP_UP_CARD"][-1]
        assert top_up_entry.actor_id == first_id
        assert top_up_entry.actor_role == "customer"
        block_entry = by_action["ACCOUNT_BLOCKED"][-1]
        assert block_entry.actor_id == blocked_actor
        assert block_entry.actor_role == "support"
        assert block_entry.object_id == str(second_id)
        first_wallet = session.scalar(select(Wallet).where(Wallet.account_id == first_id))
        second_wallet = session.scalar(select(Wallet).where(Wallet.account_id == second_id))
        assert first_wallet is not None and second_wallet is not None
        first_credit = session.scalar(
            select(func.coalesce(func.sum(LedgerEntry.available_delta), 0)).where(
                LedgerEntry.wallet_id == first_wallet.id
            )
        )
        second_credit = session.scalar(
            select(func.coalesce(func.sum(LedgerEntry.available_delta), 0)).where(
                LedgerEntry.wallet_id == second_wallet.id
            )
        )
        assert first_credit == Decimal("25.00")
        assert second_credit == Decimal("0.00")


def test_blocked_accounts_keep_reads_but_cannot_start_money_movements(api_env):
    client, auth = api_env.client, api_env.auth
    customer_id = _register_customer(client, "01000001011", "Blocked Customer")
    agent_id = _create_agent(client, auth, uuid4(), "01100001011", "HC4-API-4")
    customer_token = _issue(auth, customer_id, "customer")
    agent_token = _issue(auth, agent_id, "agent")
    support_token = _issue(auth, uuid4(), "support")
    admin_token = _issue(auth, uuid4(), "admin")

    blocked = client.post(
        f"/accounts/{customer_id}/block",
        headers=_headers(support_token),
        json={"reason": "suspected fraud"},
    )
    assert blocked.status_code == 200

    assert client.get("/accounts/me", headers=_headers(customer_token)).status_code == 200
    assert client.get("/wallet/balance", headers=_headers(customer_token)).status_code == 200
    assert client.get("/wallet/transactions", headers=_headers(customer_token)).status_code == 200
    verification = client.post(
        "/accounts/me/verification-requests",
        headers=_headers(customer_token),
        json={"simulated_outcome": "approved"},
    )
    assert verification.status_code == 403
    assert verification.json() == {"detail": "account blocked"}
    top_up = client.post(
        "/wallet/top-ups/card",
        headers={**_headers(customer_token), "Idempotency-Key": "blocked-card"},
        json={"amount": "50.00", "card_token": "ok-card"},
    )
    assert top_up.status_code == 403
    assert top_up.json() == {"detail": "account blocked"}
    agent_top_up = client.post(
        "/wallet/top-ups/agent",
        headers={**_headers(agent_token), "Idempotency-Key": "blocked-agent-top-up"},
        json={"customer_phone_number": "01000001011", "amount": "10.00"},
    )
    assert agent_top_up.status_code == 403
    assert agent_top_up.json() == {"detail": "account blocked"}

    assert (
        client.post(
            f"/accounts/{customer_id}/unblock",
            headers=_headers(admin_token),
        ).status_code
        == 200
    )
    allowed = client.post(
        "/wallet/top-ups/card",
        headers={**_headers(customer_token), "Idempotency-Key": "unblocked-card"},
        json={"amount": "50.00", "card_token": "ok-card"},
    )
    assert allowed.status_code == 201, allowed.text

    assert (
        client.post(
            f"/accounts/{agent_id}/block",
            headers=_headers(support_token),
            json={"reason": "agent review"},
        ).status_code
        == 200
    )
    blocked_agent = client.post(
        "/wallet/top-ups/card",
        headers={**_headers(agent_token), "Idempotency-Key": "blocked-agent-card"},
        json={"amount": "50.00", "card_token": "ok-card"},
    )
    assert blocked_agent.status_code == 403
    assert blocked_agent.json() == {"detail": "account blocked"}


def test_openapi_keeps_public_routes_anonymous_and_documents_bearer_auth(api_env):
    schema = api_env.application.openapi()
    schemes = schema["components"]["securitySchemes"]
    bearer_names = {
        name for name, value in schemes.items() if value.get("scheme", "").lower() == "bearer"
    }
    assert bearer_names

    def security(path, method):
        return schema["paths"][path][method].get("security", [])

    public_operations = [
        ("/health", "get"),
        ("/accounts/customers", "post"),
        ("/catalog/billers", "get"),
    ]
    for path, method in public_operations:
        assert security(path, method) == [], (path, method)

    protected_operations = [
        ("/accounts/me", "get"),
        ("/wallet/balance", "get"),
        ("/catalog/billers", "post"),
        ("/api/payments/inquiries", "post"),
        ("/api/payments", "post"),
        ("/api/admin/daily-totals", "get"),
    ]
    for path, method in protected_operations:
        requirements = security(path, method)
        assert any(set(requirement) & bearer_names for requirement in requirements), (
            path,
            method,
            requirements,
        )
