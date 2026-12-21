"""HTTP contract for account lookup, wallet balance and wallet transaction history."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet import models  # noqa: F401  (register wallet tables)
from app.accounts_wallet.models import Account, AccountStatus, LedgerEntry, LedgerEntryType
from app.accounts_wallet.service import register_customer
from app.main import create_app
from app.payment_processing.contracts import Principal
from app.shared.db import Base, get_session

START = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)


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


def _register(session, phone: str, name: str):
    return register_customer(
        session,
        phone_number=phone,
        display_name=name,
        password="CorrectHorse1!",
    )


def _authenticate(auth, token: str, account_id, role: str = "customer") -> str:
    auth.principals[token] = Principal(account_id=account_id, role=role)
    return token


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _seed_account_with_block(
    testing_session,
    auth,
    *,
    phone: str,
    reason: str,
    blocked_until: datetime | None,
):
    with testing_session() as session:
        account, _wallet = _register(session, phone, "Blocked Read Customer")
        account.status = AccountStatus.BLOCKED
        account.block_reason = reason
        account.blocked_until = blocked_until
        session.commit()
        account_id = account.id
    token = _authenticate(auth, f"token-{phone}", account_id)
    return account_id, token


def _seed_entry(
    session, wallet, *, entry_type, available, held, reference, minute: int, description=""
):
    session.add(
        LedgerEntry(
            wallet_id=wallet.id,
            type=entry_type,
            available_delta=Decimal(available),
            held_delta=Decimal(held),
            reference=reference,
            description=description,
            created_at=START + timedelta(minutes=minute),
        )
    )
    session.flush()


def _seed_wallet(session) -> tuple[object, object]:
    account, wallet = _register(session, "01000000201", "Salma Youssef")
    _seed_entry(
        session,
        wallet,
        entry_type=LedgerEntryType.TOP_UP,
        available="250.00",
        held="0.00",
        reference="seed-top-up",
        minute=1,
    )
    _seed_entry(
        session,
        wallet,
        entry_type=LedgerEntryType.PAYMENT_HOLD,
        available="-40.00",
        held="40.00",
        reference="pay-1",
        minute=2,
    )
    session.commit()
    return account, wallet


def test_get_my_account_returns_the_authenticated_account(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        account, _ = _register(session, "01000000202", "Omar Farouk")
        session.commit()
        token = _authenticate(auth, "token-self", account.id)

    response = client.get("/accounts/me", headers=_headers(token))

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(account.id)
    assert body["phone_number"] == "01000000202"
    assert body["display_name"] == "Omar Farouk"
    assert body["kind"] == "CUSTOMER"
    assert body["status"] == "ACTIVE"


def test_get_my_account_requires_authentication(api_env):
    client, _, _ = api_env

    response = client.get("/accounts/me")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_get_my_account_rejects_invalid_token(api_env):
    client, _, _ = api_env

    response = client.get("/accounts/me", headers=_headers("not-a-real-token"))

    assert response.status_code == 401


def test_get_account_by_id_allows_the_owner(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        account, _ = _register(session, "01000000203", "Owner")
        session.commit()
        token = _authenticate(auth, "token-owner", account.id)

    response = client.get(f"/accounts/{account.id}", headers=_headers(token))

    assert response.status_code == 200
    assert response.json()["id"] == str(account.id)


def test_get_account_by_id_forbids_another_customer(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        other, _ = _register(session, "01000000204", "Other Customer")
        session.commit()
        token = _authenticate(auth, "token-other", other.id)

    response = client.get(f"/accounts/{uuid4()}", headers=_headers(token))

    assert response.status_code == 403
    assert response.json() == {"detail": "forbidden"}


def test_get_account_by_id_allows_support_to_read_any_account(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        customer, _ = _register(session, "01000000205", "Any Customer")
        session.commit()
        _authenticate(auth, "token-support", uuid4(), role="support")

    response = client.get(f"/accounts/{customer.id}", headers=_headers("token-support"))

    assert response.status_code == 200
    assert response.json()["id"] == str(customer.id)


def test_get_account_by_id_returns_404_for_unknown_account(api_env):
    client, _, auth = api_env
    _authenticate(auth, "token-support", uuid4(), role="support")

    response = client.get(f"/accounts/{uuid4()}", headers=_headers("token-support"))

    assert response.status_code == 404
    assert response.json() == {"detail": "account not found"}


def test_get_account_by_id_rejects_malformed_id(api_env):
    client, _, auth = api_env
    _authenticate(auth, "token-support", uuid4(), role="support")

    response = client.get("/accounts/not-a-uuid", headers=_headers("token-support"))

    assert response.status_code == 422


@pytest.mark.parametrize(
    ("block_state", "expected_status"),
    [
        ("permanent", "BLOCKED"),
        ("active-temporary", "BLOCKED"),
        ("expired-temporary", "ACTIVE"),
    ],
)
def test_account_reads_project_effective_status_and_block_metadata(
    api_env, block_state, expected_status
):
    client, testing_session, auth = api_env
    now = datetime.now(UTC)
    if block_state == "permanent":
        blocked_until = None
    elif block_state == "active-temporary":
        blocked_until = now + timedelta(minutes=10)
    else:
        blocked_until = now - timedelta(minutes=10)
    reason = f"{block_state} block reason"
    account_id, token = _seed_account_with_block(
        testing_session,
        auth,
        phone="01000000210",
        reason=reason,
        blocked_until=blocked_until,
    )

    for endpoint in ("/accounts/me", f"/accounts/{account_id}"):
        response = client.get(endpoint, headers=_headers(token))

        assert response.status_code == 200
        body = response.json()
        assert body["id"] == str(account_id)
        assert body["status"] == expected_status
        assert body["block_reason"] == reason
        if blocked_until is None:
            assert body["blocked_until"] is None
        else:
            returned_until = datetime.fromisoformat(body["blocked_until"].replace("Z", "+00:00"))
            assert _as_utc(returned_until) == _as_utc(blocked_until)

    with testing_session() as session:
        stored = session.get(Account, account_id)
        assert stored is not None
        assert stored.status is AccountStatus.BLOCKED
        assert stored.block_reason == reason
        if blocked_until is None:
            assert stored.blocked_until is None
        else:
            assert _as_utc(stored.blocked_until) == _as_utc(blocked_until)


def test_wallet_balance_returns_ledger_derived_available_and_held(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        account, _ = _seed_wallet(session)
        token = _authenticate(auth, "token-balance", account.id)

    response = client.get("/wallet/balance", headers=_headers(token))

    assert response.status_code == 200
    assert response.json() == {
        "available": "210.00",
        "held": "40.00",
        "currency": "EGP",
    }


def test_wallet_balance_returns_404_when_the_account_has_no_wallet(api_env):
    client, _, auth = api_env
    token = _authenticate(auth, "token-no-wallet", uuid4())

    response = client.get("/wallet/balance", headers=_headers(token))

    assert response.status_code == 404
    assert response.json() == {"detail": "wallet not found"}


def test_wallet_balance_forbids_support_role(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        account, _ = _seed_wallet(session)
        token = _authenticate(auth, "token-support-wallet", account.id, role="support")

    response = client.get("/wallet/balance", headers=_headers(token))

    assert response.status_code == 403
    assert response.json() == {"detail": "payer role required"}


def test_wallet_transactions_are_scoped_to_the_caller_and_newest_first(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        account, wallet = _seed_wallet(session)
        other, other_wallet = _register(session, "01000000206", "Other Wallet")
        _seed_entry(
            session,
            other_wallet,
            entry_type=LedgerEntryType.TOP_UP,
            available="999.00",
            held="0.00",
            reference="other-top-up",
            minute=3,
        )
        session.commit()
        token = _authenticate(auth, "token-history", account.id)

    response = client.get("/wallet/transactions", headers=_headers(token))

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert body["limit"] == 20
    assert body["offset"] == 0
    references = [item["reference"] for item in body["items"]]
    assert references == ["pay-1", "seed-top-up"]
    assert body["items"][0]["type"] == "PAYMENT_HOLD"
    assert body["items"][0]["available_delta"] == "-40.00"
    assert body["items"][0]["held_delta"] == "40.00"
    assert "other-top-up" not in references


def test_wallet_transactions_support_pagination(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        account, wallet = _seed_wallet(session)
        _seed_entry(
            session,
            wallet,
            entry_type=LedgerEntryType.REFUND,
            available="10.00",
            held="0.00",
            reference="pay-1",
            minute=4,
        )
        session.commit()
        token = _authenticate(auth, "token-page", account.id)

    response = client.get(
        "/wallet/transactions",
        params={"limit": 2, "offset": 1},
        headers=_headers(token),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert body["limit"] == 2
    assert body["offset"] == 1
    assert [item["type"] for item in body["items"]] == ["PAYMENT_HOLD", "TOP_UP"]


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"limit": "many"},
    ],
    ids=["zero-limit", "limit-too-large", "negative-offset", "non-numeric-limit"],
)
def test_wallet_transactions_validate_pagination(api_env, params):
    client, testing_session, auth = api_env
    with testing_session() as session:
        account, _ = _seed_wallet(session)
        token = _authenticate(auth, "token-invalid-page", account.id)

    response = client.get("/wallet/transactions", params=params, headers=_headers(token))

    assert response.status_code == 422


def test_wallet_transactions_require_authentication(api_env):
    client, _, _ = api_env

    response = client.get("/wallet/transactions")

    assert response.status_code == 401


def test_blocked_customer_can_still_read_balance_and_history(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        account, _ = _seed_wallet(session)
        account.status = AccountStatus.BLOCKED
        session.commit()
        token = _authenticate(auth, "token-blocked-reader", account.id)

    balance = client.get("/wallet/balance", headers=_headers(token))
    history = client.get("/wallet/transactions", headers=_headers(token))

    assert balance.status_code == 200
    assert history.status_code == 200
    assert history.json()["total"] == 2
