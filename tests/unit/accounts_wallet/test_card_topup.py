"""HTTP contract for simulated card top-up (US-05) with idempotency."""

from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet import models  # noqa: F401  (register wallet tables)
from app.accounts_wallet.models import (
    Account,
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


def _account(testing_session, auth, phone: str = "01500000001", role: str = "customer"):
    with testing_session() as session:
        account, _ = register_customer(
            session,
            phone_number=phone,
            display_name="Card Customer",
            password="CorrectHorse1!",
        )
        session.commit()
        account_id = account.id
    token = f"token-{phone}"
    auth.principals[token] = Principal(account_id=account_id, role=role)
    return account_id, token


def _headers(token: str, key: str | None = "idem-key-1") -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return headers


def _payload(**overrides):
    values = {"amount": "500.00", "card_token": "ok-4242"}
    values.update(overrides)
    return values


def _post(client, token, payload=None, key="idem-key-1"):
    return client.post(
        "/wallet/top-ups/card",
        json=payload or _payload(),
        headers=_headers(token, key),
    )


def test_card_top_up_credits_the_wallet_and_writes_one_ledger_entry(api_env):
    client, testing_session, auth = api_env
    account_id, token = _account(testing_session, auth)

    response = _post(client, token)

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "COMPLETED"
    assert body["method"] == "SIMULATED_CARD"
    assert body["amount"] == "500.00"
    assert body["failure_reason"] is None
    assert body["ledger_entry_id"] is not None
    assert body["reference"].startswith("topup-")

    with testing_session() as session:
        top_up = session.scalar(select(WalletTopUp))
        entry = session.scalar(select(LedgerEntry))
        assert top_up is not None
        assert top_up.status is TopUpStatus.COMPLETED
        assert top_up.method is TopUpMethod.SIMULATED_CARD
        assert str(top_up.id) == body["id"]
        assert entry is not None
        assert entry.type is LedgerEntryType.TOP_UP
        assert entry.available_delta == Decimal("500.00")
        assert entry.held_delta == Decimal("0.00")
        assert entry.wallet_id == top_up.wallet_id
        assert entry.reference == top_up.reference

    balance = client.get("/wallet/balance", headers={"Authorization": f"Bearer {token}"})
    assert balance.json() == {"available": "500.00", "held": "0.00", "currency": "EGP"}


def test_card_top_up_accepts_an_amount_without_decimal_places(api_env):
    client, testing_session, auth = api_env
    _, token = _account(testing_session, auth)

    response = _post(client, token, _payload(amount="500"))

    assert response.status_code == 201
    assert response.json()["amount"] == "500.00"


def test_repeating_the_same_key_and_payload_returns_the_original_top_up(api_env):
    client, testing_session, auth = api_env
    _, token = _account(testing_session, auth)
    first = _post(client, token, key="same-key")
    assert first.status_code == 201

    second = _post(client, token, key="same-key")

    assert second.status_code == 201
    assert second.json()["id"] == first.json()["id"]
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 1
        assert session.scalar(select(func.count()).select_from(LedgerEntry)) == 1


def test_reusing_a_key_with_a_different_amount_conflicts(api_env):
    client, testing_session, auth = api_env
    _, token = _account(testing_session, auth)
    assert _post(client, token, key="conflict-key").status_code == 201

    response = _post(client, token, _payload(amount="600.00"), key="conflict-key")

    assert response.status_code == 409
    assert response.json() == {"detail": "idempotency key reused with a different request"}
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 1
        assert session.scalar(select(func.count()).select_from(LedgerEntry)) == 1


def test_reusing_a_key_with_a_different_card_conflicts(api_env):
    client, testing_session, auth = api_env
    _, token = _account(testing_session, auth)
    assert _post(client, token, key="card-conflict").status_code == 201

    response = _post(client, token, _payload(card_token="ok-9999"), key="card-conflict")

    assert response.status_code == 409
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 1


def test_declined_card_creates_no_ledger_entry_and_returns_a_reason(api_env):
    client, testing_session, auth = api_env
    _, token = _account(testing_session, auth)

    response = _post(client, token, _payload(card_token="declined-4242"), key="declined-key")

    assert response.status_code == 402
    body = response.json()
    assert body["detail"] == "card declined"
    assert body["status"] == "FAILED"
    assert body["top_up_id"]
    with testing_session() as session:
        top_up = session.scalar(select(WalletTopUp))
        assert top_up is not None
        assert top_up.status is TopUpStatus.FAILED
        assert top_up.failure_reason == "card declined"
        assert top_up.ledger_entry_id is None
        assert session.scalar(select(func.count()).select_from(LedgerEntry)) == 0

    balance = client.get("/wallet/balance", headers={"Authorization": f"Bearer {token}"})
    assert balance.json()["available"] == "0.00"


def test_repeating_a_declined_top_up_returns_the_same_failed_result(api_env):
    client, testing_session, auth = api_env
    _, token = _account(testing_session, auth)
    first = _post(client, token, _payload(card_token="declined-1"), key="declined-same")
    assert first.status_code == 402

    second = _post(client, token, _payload(card_token="declined-1"), key="declined-same")

    assert second.status_code == 402
    assert second.json()["top_up_id"] == first.json()["top_up_id"]
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 1
        assert session.scalar(select(func.count()).select_from(LedgerEntry)) == 0


def test_unknown_simulated_card_is_rejected(api_env):
    client, testing_session, auth = api_env
    _, token = _account(testing_session, auth)

    response = _post(client, token, _payload(card_token="random-card"), key="invalid-card")

    assert response.status_code == 422
    assert response.json() == {"detail": "invalid simulated card"}
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 0
        assert session.scalar(select(func.count()).select_from(LedgerEntry)) == 0


def test_blocked_customer_cannot_top_up(api_env):
    client, testing_session, auth = api_env
    account_id, token = _account(testing_session, auth)
    with testing_session() as session:
        block_account(session, account_id, reason="suspected fraud")
        session.commit()

    response = _post(client, token, key="blocked-key")

    assert response.status_code == 403
    assert response.json() == {"detail": "account blocked"}
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 0
        assert session.scalar(select(func.count()).select_from(LedgerEntry)) == 0


def test_agent_role_can_fund_its_own_wallet_by_card(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        agent, _wallet = register_agent(
            session,
            phone_number="01500000020",
            display_name="Card Agent",
            terminal_code=f"AG-CARD-{uuid4().hex[:8]}",
            shop_name="Agent Shop",
            shop_address="1 Market Street",
            password="CorrectHorse1!",
        )
        session.commit()
        agent_id = agent.id
    token = "agent-card-token"
    auth.principals[token] = Principal(account_id=agent_id, role="agent")

    response = _post(client, token, _payload(amount="250.00"), key="agent-card")

    assert response.status_code == 201
    assert response.json()["method"] == "SIMULATED_CARD"
    assert response.json()["amount"] == "250.00"
    balance = client.get("/wallet/balance", headers=_headers(token))
    assert balance.json()["available"] == "250.00"
    with testing_session() as session:
        top_up = session.scalar(select(WalletTopUp))
        assert top_up is not None
        assert top_up.initiated_by_id == agent_id
        entry = session.scalar(select(AuditEntry).where(AuditEntry.action == "WALLET_TOP_UP_CARD"))
        assert entry is not None
        assert entry.actor_id == agent_id
        assert entry.actor_role == "agent"


def test_card_top_up_replay_while_blocked_returns_original(api_env):
    client, testing_session, auth = api_env
    account_id, token = _account(testing_session, auth, phone="01500000021")
    first = _post(client, token, key="blocked-replay")
    assert first.status_code == 201
    with testing_session() as session:
        block_account(session, account_id, reason="suspected fraud")
        session.commit()

    replay = _post(client, token, key="blocked-replay")

    assert replay.status_code == 201
    assert replay.json()["id"] == first.json()["id"]
    balance = client.get("/wallet/balance", headers=_headers(token))
    assert balance.json()["available"] == "500.00"
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 1
        assert session.scalar(select(func.count()).select_from(LedgerEntry)) == 1
        assert (
            session.scalar(
                select(func.count())
                .select_from(AuditEntry)
                .where(AuditEntry.action == "WALLET_TOP_UP_CARD")
            )
            == 1
        )


def test_card_top_up_route_rolls_back_when_audit_write_fails(api_env, monkeypatch):
    client, testing_session, auth = api_env
    _, token = _account(testing_session, auth, phone="01500000022")

    def fail_audit(*_args, **_kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr("app.accounts_wallet.service.record_audit", fail_audit)

    with pytest.raises(RuntimeError, match="audit unavailable"):
        _post(client, token, key="audit-fails")

    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 0
        assert session.scalar(select(func.count()).select_from(LedgerEntry)) == 0
        assert (
            session.scalar(
                select(func.count())
                .select_from(AuditEntry)
                .where(AuditEntry.action == "WALLET_TOP_UP_CARD")
            )
            == 0
        )
    balance = client.get("/wallet/balance", headers=_headers(token))
    assert balance.json()["available"] == "0.00"


def test_card_top_up_has_no_business_maximum_wallet_balance(api_env):
    client, testing_session, auth = api_env
    _, token = _account(testing_session, auth, phone="01500000023")

    first = _post(client, token, _payload(amount="999999999999.99"), key="large-1")
    second = _post(client, token, _payload(amount="500000000000.01"), key="large-2")

    assert first.status_code == 201
    assert second.status_code == 201
    balance = client.get("/wallet/balance", headers=_headers(token))
    assert balance.status_code == 200
    assert balance.json() == {
        "available": "1500000000000.00",
        "held": "0.00",
        "currency": "EGP",
    }


def test_card_top_up_requires_payer_role(api_env):
    client, testing_session, auth = api_env
    _, token = _account(testing_session, auth, role="support")

    response = _post(client, token)

    assert response.status_code == 403
    assert response.json() == {"detail": "payer role required"}


def test_card_top_up_requires_authentication(api_env):
    client, _, _ = api_env

    response = client.post(
        "/wallet/top-ups/card",
        json=_payload(),
        headers={"Idempotency-Key": "no-auth"},
    )

    assert response.status_code == 401


@pytest.mark.parametrize(
    "payload",
    [
        _payload(amount="0.00"),
        _payload(amount="-5.00"),
        _payload(amount="1.001"),
        _payload(card_token=""),
        {key: value for key, value in _payload().items() if key != "card_token"},
        {**_payload(), "unexpected": "field"},
    ],
    ids=["zero", "negative", "three-decimals", "empty-card", "missing-card", "extra-field"],
)
def test_card_top_up_validates_the_body(api_env, payload):
    client, testing_session, auth = api_env
    _, token = _account(testing_session, auth)

    response = _post(client, token, payload, key=f"invalid-{uuid4().hex}")

    assert response.status_code == 422
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 0


def test_card_top_up_requires_an_idempotency_key(api_env):
    client, testing_session, auth = api_env
    _, token = _account(testing_session, auth)

    response = _post(client, token, key=None)

    assert response.status_code == 422
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 0


def test_card_top_up_rejects_a_blank_idempotency_key(api_env):
    client, testing_session, auth = api_env
    _, token = _account(testing_session, auth)

    response = _post(client, token, key="   ")

    assert response.status_code == 422
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(WalletTopUp)) == 0


def test_other_accounts_do_not_see_the_credit(api_env):
    client, testing_session, auth = api_env
    _, token = _account(testing_session, auth, phone="01500000002")
    _, other_token = _account(testing_session, auth, phone="01500000003")
    assert _post(client, token, key="owner-only").status_code == 201

    other_balance = client.get(
        "/wallet/balance",
        headers={"Authorization": f"Bearer {other_token}"},
    )

    assert other_balance.json()["available"] == "0.00"
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(Account)) == 2
