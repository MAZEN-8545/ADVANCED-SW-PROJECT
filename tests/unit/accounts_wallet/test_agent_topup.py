"""HTTP contract for agent cash top-up (US-06), including A24 and idempotency."""

from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet import models  # noqa: F401  (register wallet tables)
from app.accounts_wallet.models import (
    AccountKind,
    LedgerEntry,
    LedgerEntryType,
    TopUpMethod,
    TopUpStatus,
    WalletTopUp,
)
from app.accounts_wallet.service import block_account, register_agent, register_customer
from app.main import create_app
from app.payment_processing.contracts import Principal
from app.shared.audit import AuditEntry
from app.shared.db import Base, get_session


class FakeAuth:
    def __init__(self) -> None:
        self.principals: dict[str, Principal] = {}

    def authenticate(self, token: str) -> Principal | None:
        return self.principals.get(token)


@pytest.fixture()
def api_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _disable_pysqlite_implicit_transactions(dbapi_connection, _record):
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin_transaction(connection):
        connection.exec_driver_sql("BEGIN")

    testing_session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    auth = FakeAuth()

    def override():
        with testing_session() as session:
            yield session

    application = create_app(auth=auth)
    application.dependency_overrides[get_session] = override

    with TestClient(application) as client:
        yield client, testing_session, auth

    application.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


def _fund(session, wallet, amount: str) -> None:
    session.add(
        LedgerEntry(
            wallet_id=wallet.id,
            type=LedgerEntryType.TOP_UP,
            available_delta=Decimal(amount),
            held_delta=Decimal("0.00"),
            reference=f"seed-{uuid4().hex[:8]}",
            description="Seed agent wallet",
        )
    )
    session.flush()


def _setup(testing_session, auth, *, agent_funds: str = "1000.00", customer_phone="01200000001"):
    with testing_session() as session:
        agent, agent_wallet = register_agent(
            session,
            phone_number="01200000099",
            display_name="Cash Agent",
            terminal_code=f"AG-{uuid4().hex[:8]}",
            shop_name="Cash Shop",
            shop_address="1 Market Street",
            password="CorrectHorse1!",
        )
        customer, customer_wallet = register_customer(
            session,
            phone_number=customer_phone,
            display_name="Cash Customer",
            password="CorrectHorse1!",
        )
        _fund(session, agent_wallet, agent_funds)
        session.commit()
        ids = {
            "agent_id": agent.id,
            "agent_wallet_id": agent_wallet.id,
            "customer_id": customer.id,
            "customer_wallet_id": customer_wallet.id,
            "customer_phone": customer_phone,
        }

    auth.principals["agent-token"] = Principal(account_id=ids["agent_id"], role="agent")
    auth.principals["customer-token"] = Principal(account_id=ids["customer_id"], role="customer")
    return ids


def _headers(token: str = "agent-token", key: str | None = "agent-idem-1"):
    headers = {"Authorization": f"Bearer {token}"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return headers


def _payload(customer_phone: str = "01200000001", amount: str = "300.00"):
    return {"customer_phone_number": customer_phone, "amount": amount}


def _post(client, payload=None, token="agent-token", key="agent-idem-1"):
    return client.post(
        "/wallet/top-ups/agent",
        json=payload or _payload(),
        headers=_headers(token, key),
    )


def _balance(client, token: str) -> str:
    response = client.get("/wallet/balance", headers={"Authorization": f"Bearer {token}"})
    return response.json()["available"]


def test_agent_cash_top_up_debits_agent_and_credits_customer_atomically(api_env):
    client, testing_session, auth = api_env
    ids = _setup(testing_session, auth)

    response = _post(client)

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "COMPLETED"
    assert body["method"] == "AGENT_CASH"
    assert body["amount"] == "300.00"
    assert body["failure_reason"] is None
    assert body["ledger_entry_id"] is not None

    assert _balance(client, "agent-token") == "700.00"
    assert _balance(client, "customer-token") == "300.00"

    with testing_session() as session:
        top_up = session.scalar(select(WalletTopUp))
        assert top_up is not None
        assert top_up.status is TopUpStatus.COMPLETED
        assert top_up.method is TopUpMethod.AGENT_CASH
        assert top_up.wallet_id == ids["customer_wallet_id"]
        assert top_up.initiated_by_id == ids["agent_id"]
        entries = list(session.scalars(select(LedgerEntry).order_by(LedgerEntry.available_delta)))
        assert len(entries) == 3  # seed + agent debit + customer credit
        debit = entries[0]
        credit = entries[1]
        assert debit.wallet_id == ids["agent_wallet_id"]
        assert debit.type is LedgerEntryType.TOP_UP
        assert debit.available_delta == Decimal("-300.00")
        assert credit.wallet_id == ids["customer_wallet_id"]
        assert credit.type is LedgerEntryType.TOP_UP
        assert credit.available_delta == Decimal("300.00")
        assert credit.id == top_up.ledger_entry_id
        assert credit.reference == debit.reference == top_up.reference


def test_repeating_the_same_agent_top_up_returns_the_original(api_env):
    client, testing_session, auth = api_env
    _setup(testing_session, auth)
    first = _post(client, key="agent-same")
    assert first.status_code == 201

    second = _post(client, key="agent-same")

    assert second.status_code == 201
    assert second.json()["id"] == first.json()["id"]
    assert _balance(client, "agent-token") == "700.00"
    assert _balance(client, "customer-token") == "300.00"
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 1
        assert session.scalar(select(func.count()).select_from(LedgerEntry)) == 3


def test_agent_top_up_replay_does_not_recheck_the_agent_balance(api_env):
    client, testing_session, auth = api_env
    _setup(testing_session, auth, agent_funds="600.00")
    assert _post(client, _payload(amount="300.00"), key="first-spend").status_code == 201
    assert _post(client, _payload(amount="300.00"), key="second-spend").status_code == 201
    assert _balance(client, "agent-token") == "0.00"

    replay = _post(client, _payload(amount="300.00"), key="first-spend")

    assert replay.status_code == 201
    assert _balance(client, "agent-token") == "0.00"
    assert _balance(client, "customer-token") == "600.00"


def test_reusing_the_key_with_a_different_amount_conflicts(api_env):
    client, testing_session, auth = api_env
    _setup(testing_session, auth)
    assert _post(client, key="agent-conflict").status_code == 201

    response = _post(client, _payload(amount="200.00"), key="agent-conflict")

    assert response.status_code == 409
    assert response.json() == {"detail": "idempotency key reused with a different request"}
    assert _balance(client, "agent-token") == "700.00"
    assert _balance(client, "customer-token") == "300.00"


def test_insufficient_agent_funds_rejects_and_changes_nothing(api_env):
    client, testing_session, auth = api_env
    _setup(testing_session, auth, agent_funds="100.00")

    response = _post(client, _payload(amount="300.00"), key="no-funds")

    assert response.status_code == 400
    assert response.json() == {"detail": "agent wallet has 100.00 available, cannot top up 300.00"}
    assert _balance(client, "agent-token") == "100.00"
    assert _balance(client, "customer-token") == "0.00"
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 0
        assert session.scalar(select(func.count()).select_from(LedgerEntry)) == 1


def test_agent_can_spend_the_exact_available_balance(api_env):
    client, testing_session, auth = api_env
    _setup(testing_session, auth, agent_funds="300.00")

    response = _post(client, _payload(amount="300.00"), key="exact")

    assert response.status_code == 201
    assert _balance(client, "agent-token") == "0.00"
    assert _balance(client, "customer-token") == "300.00"


def test_unknown_customer_phone_returns_404(api_env):
    client, testing_session, auth = api_env
    _setup(testing_session, auth)

    response = _post(client, _payload(customer_phone="01200009999"), key="unknown-customer")

    assert response.status_code == 404
    assert response.json() == {"detail": "customer account not found"}
    assert _balance(client, "agent-token") == "1000.00"


def test_customer_phone_pointing_to_an_agent_is_not_a_valid_target(api_env):
    client, testing_session, auth = api_env
    _setup(testing_session, auth)

    response = _post(client, _payload(customer_phone="01200000099"), key="agent-target")

    assert response.status_code == 404
    assert response.json() == {"detail": "customer account not found"}
    assert _balance(client, "agent-token") == "1000.00"


def test_blocked_customer_cannot_receive_an_agent_top_up(api_env):
    client, testing_session, auth = api_env
    ids = _setup(testing_session, auth)
    with testing_session() as session:
        block_account(session, ids["customer_id"], reason="suspected fraud")
        session.commit()

    response = _post(client, key="blocked-customer")

    assert response.status_code == 403
    assert response.json() == {"detail": "account blocked"}
    assert _balance(client, "agent-token") == "1000.00"
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 0
        assert session.scalar(select(func.count()).select_from(LedgerEntry)) == 1


def test_blocked_agent_cannot_top_up_a_customer(api_env):
    client, testing_session, auth = api_env
    ids = _setup(testing_session, auth)
    with testing_session() as session:
        block_account(session, ids["agent_id"], reason="suspected fraud")
        session.commit()

    response = _post(client, key="blocked-agent")

    assert response.status_code == 403
    assert response.json() == {"detail": "account blocked"}
    assert _balance(client, "customer-token") == "0.00"


@pytest.mark.parametrize("blocked_role", ["customer", "agent"])
def test_agent_cash_top_up_replay_while_blocked_returns_original(api_env, blocked_role):
    client, testing_session, auth = api_env
    ids = _setup(testing_session, auth)
    first = _post(client, key="blocked-replay-agent")
    assert first.status_code == 201
    blocked_account_id = ids["customer_id"] if blocked_role == "customer" else ids["agent_id"]
    with testing_session() as session:
        block_account(session, blocked_account_id, reason="suspected fraud")
        session.commit()

    replay = _post(client, key="blocked-replay-agent")

    assert replay.status_code == 201
    assert replay.json()["id"] == first.json()["id"]
    assert _balance(client, "agent-token") == "700.00"
    assert _balance(client, "customer-token") == "300.00"
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 1
        assert session.scalar(select(func.count()).select_from(LedgerEntry)) == 3
        assert (
            session.scalar(
                select(func.count())
                .select_from(AuditEntry)
                .where(AuditEntry.action == "WALLET_TOP_UP_AGENT")
            )
            == 1
        )


def test_agent_cash_top_up_route_rolls_back_when_audit_write_fails(api_env, monkeypatch):
    client, testing_session, auth = api_env
    _setup(testing_session, auth)

    def fail_audit(*_args, **_kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr("app.accounts_wallet.service.record_audit", fail_audit)

    with pytest.raises(RuntimeError, match="audit unavailable"):
        _post(client, key="audit-fails")

    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 0
        assert session.scalar(select(func.count()).select_from(LedgerEntry)) == 1
        assert (
            session.scalar(
                select(func.count())
                .select_from(AuditEntry)
                .where(AuditEntry.action == "WALLET_TOP_UP_AGENT")
            )
            == 0
        )
    assert _balance(client, "agent-token") == "1000.00"
    assert _balance(client, "customer-token") == "0.00"


def test_customer_role_cannot_use_the_agent_top_up_endpoint(api_env):
    client, testing_session, auth = api_env
    _setup(testing_session, auth)

    response = _post(client, token="customer-token", key="wrong-role")

    assert response.status_code == 403
    assert response.json() == {"detail": "agent role required"}


def test_agent_top_up_requires_authentication(api_env):
    client, _, _ = api_env

    response = client.post(
        "/wallet/top-ups/agent",
        json=_payload(),
        headers={"Idempotency-Key": "no-auth-agent"},
    )

    assert response.status_code == 401


@pytest.mark.parametrize(
    "payload",
    [
        _payload(amount="0.00"),
        _payload(amount="-1.00"),
        _payload(amount="1.001"),
        {"amount": "10.00"},
        {"customer_phone_number": "01200000001"},
        {**_payload(), "unexpected": "field"},
    ],
    ids=["zero", "negative", "three-decimals", "missing-phone", "missing-amount", "extra-field"],
)
def test_agent_top_up_validates_the_body(api_env, payload):
    client, testing_session, auth = api_env
    _setup(testing_session, auth)

    response = _post(client, payload, key=f"invalid-{uuid4().hex}")

    assert response.status_code == 422
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 0


def test_agent_top_up_requires_an_idempotency_key(api_env):
    client, testing_session, auth = api_env
    _setup(testing_session, auth)

    response = _post(client, key=None)

    assert response.status_code == 422
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 0


def test_agent_top_up_target_must_be_a_customer_kind(api_env):
    client, testing_session, auth = api_env
    ids = _setup(testing_session, auth)
    assert ids["customer_id"]

    with testing_session() as session:
        kinds = {row.kind for row in session.scalars(select(models.Account))}

    assert kinds == {AccountKind.AGENT, AccountKind.CUSTOMER}
