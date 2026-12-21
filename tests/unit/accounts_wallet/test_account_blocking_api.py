"""US-26: support/admin account block and unblock HTTP contract."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet import models  # noqa: F401  (register wallet tables)
from app.accounts_wallet.models import Account, AccountStatus, Customer
from app.accounts_wallet.service import register_customer
from app.main import create_app
from app.payment_processing.contracts import Principal
from app.shared.audit import AuditEntry
from app.shared.db import Base, get_session

BLOCK_ACTION = "ACCOUNT_BLOCKED"
UNBLOCK_ACTION = "ACCOUNT_UNBLOCKED"
UPGRADE_ACTION = "ACCOUNT_VERIFICATION_UPGRADED"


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


def _seed_customer(testing_session, phone: str = "01000000501"):
    with testing_session() as session:
        customer, _wallet = register_customer(
            session,
            phone_number=phone,
            display_name="Blocking API Customer",
            password="CorrectHorse1!",
        )
        session.commit()
        return customer.id


def _seed_blocked_customer(
    testing_session,
    *,
    phone: str = "01000000502",
    reason: str = "suspected fraud",
    blocked_until: datetime | None = None,
):
    customer_id = _seed_customer(testing_session, phone=phone)
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer is not None
        customer.status = AccountStatus.BLOCKED
        customer.block_reason = reason
        customer.blocked_until = blocked_until
        session.commit()
    return customer_id


def _auth(
    auth: FakeAuth,
    account_id,
    *,
    role: str = "support",
    token: str | None = None,
) -> dict[str, str]:
    token = token or f"{role}-{uuid4().hex}"
    auth.principals[token] = Principal(account_id=account_id, role=role)
    return {"Authorization": f"Bearer {token}"}


def _entries(testing_session, action: str) -> list[AuditEntry]:
    with testing_session() as session:
        return list(
            session.scalars(
                select(AuditEntry).where(AuditEntry.action == action).order_by(AuditEntry.id)
            )
        )


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _block_url(account_id) -> str:
    return f"/accounts/{account_id}/block"


def _unblock_url(account_id) -> str:
    return f"/accounts/{account_id}/unblock"


def test_support_blocks_account_permanently_with_trimmed_reason_and_audit(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)
    staff_id = uuid4()

    response = client.post(
        _block_url(customer_id),
        json={"reason": "  suspected fraud  "},
        headers=_auth(auth, staff_id, role="support"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "id": str(customer_id),
        "status": "BLOCKED",
        "block_reason": "suspected fraud",
        "blocked_until": None,
    }
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer is not None
        assert customer.status is AccountStatus.BLOCKED
        assert customer.block_reason == "suspected fraud"
        assert customer.blocked_until is None
    entries = _entries(testing_session, BLOCK_ACTION)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.actor_id == staff_id
    assert entry.actor_role == "support"
    assert entry.object_type == "account"
    assert entry.object_id == str(customer_id)
    assert entry.reason == "suspected fraud"
    assert entry.details == {"blocked_until": None}


def test_admin_creates_temporary_block_with_expiry(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)
    admin_id = uuid4()
    until = datetime.now(UTC) + timedelta(minutes=10)

    response = client.post(
        _block_url(customer_id),
        json={"reason": "suspected fraud", "blocked_until": until.isoformat()},
        headers=_auth(auth, admin_id, role="admin"),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(customer_id)
    assert body["status"] == "BLOCKED"
    assert body["block_reason"] == "suspected fraud"
    returned_until = datetime.fromisoformat(body["blocked_until"].replace("Z", "+00:00"))
    assert _utc(returned_until) == _utc(until)
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer is not None
        assert _utc(customer.blocked_until) == _utc(until)
    entries = _entries(testing_session, BLOCK_ACTION)
    assert len(entries) == 1
    assert entries[0].actor_id == admin_id
    assert entries[0].actor_role == "admin"
    assert entries[0].details == {"blocked_until": until.isoformat()}


@pytest.mark.parametrize("role", ["support", "admin"])
def test_staff_can_unblock_blocked_account_and_audit_is_recorded(api_env, role):
    client, testing_session, auth = api_env
    customer_id = _seed_blocked_customer(testing_session)
    staff_id = uuid4()

    response = client.post(
        _unblock_url(customer_id),
        headers=_auth(auth, staff_id, role=role),
    )

    assert response.status_code == 200
    assert response.json() == {
        "id": str(customer_id),
        "status": "ACTIVE",
        "block_reason": None,
        "blocked_until": None,
    }
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer is not None
        assert customer.status is AccountStatus.ACTIVE
        assert customer.block_reason is None
        assert customer.blocked_until is None
    entries = _entries(testing_session, UNBLOCK_ACTION)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.actor_id == staff_id
    assert entry.actor_role == role
    assert entry.object_type == "account"
    assert entry.object_id == str(customer_id)
    assert entry.reason is None
    assert entry.details == {"previous_reason": "suspected fraud"}


@pytest.mark.parametrize(
    ("url_builder", "payload"),
    [(_block_url, {"reason": "suspected fraud"}), (_unblock_url, None)],
    ids=["block", "unblock"],
)
@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer not-a-real-token"}],
    ids=["missing", "invalid"],
)
def test_block_and_unblock_require_authentication(api_env, url_builder, payload, headers):
    client, testing_session, _auth_port = api_env
    customer_id = _seed_customer(testing_session)

    response = client.post(url_builder(customer_id), json=payload, headers=headers)

    assert response.status_code == 401
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer is not None
        assert customer.status is AccountStatus.ACTIVE
    assert _entries(testing_session, BLOCK_ACTION) == []
    assert _entries(testing_session, UNBLOCK_ACTION) == []


@pytest.mark.parametrize(
    ("url_builder", "payload"),
    [(_block_url, {"reason": "suspected fraud"}), (_unblock_url, None)],
    ids=["block", "unblock"],
)
@pytest.mark.parametrize("role", ["customer", "agent", "platform"])
def test_non_staff_roles_are_forbidden(api_env, url_builder, payload, role):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)

    response = client.post(
        url_builder(customer_id),
        json=payload,
        headers=_auth(auth, uuid4(), role=role),
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "staff role required"}
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer is not None
        assert customer.status is AccountStatus.ACTIVE
    assert _entries(testing_session, BLOCK_ACTION) == []
    assert _entries(testing_session, UNBLOCK_ACTION) == []


@pytest.mark.parametrize(
    ("url_builder", "payload"),
    [(_block_url, {"reason": "suspected fraud"}), (_unblock_url, None)],
    ids=["block", "unblock"],
)
def test_unknown_account_returns_not_found(api_env, url_builder, payload):
    client, testing_session, auth = api_env

    response = client.post(
        url_builder(uuid4()),
        json=payload,
        headers=_auth(auth, uuid4(), role="support"),
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "account not found"}
    assert _entries(testing_session, BLOCK_ACTION) == []
    assert _entries(testing_session, UNBLOCK_ACTION) == []


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"reason": ""},
        {"reason": "   "},
        {"reason": None},
        {"reason": "x" * 201},
        {"reason": "suspected fraud", "actor_id": str(uuid4())},
        {"reason": "suspected fraud", "actor_role": "support"},
        {"reason": "suspected fraud", "account_id": str(uuid4())},
        {"reason": "suspected fraud", "status": "ACTIVE"},
        {"reason": "suspected fraud", "unexpected": "field"},
        {"reason": "suspected fraud", "blocked_until": "not-a-date"},
        {
            "reason": "suspected fraud",
            "blocked_until": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
        },
        {
            "reason": "suspected fraud",
            "blocked_until": (datetime.now(UTC) + timedelta(minutes=10))
            .replace(tzinfo=None)
            .isoformat(),
        },
    ],
    ids=[
        "missing-reason",
        "empty-reason",
        "whitespace-reason",
        "null-reason",
        "reason-too-long",
        "actor-id-forged",
        "actor-role-forged",
        "account-id-forged",
        "status-forged",
        "unexpected-field",
        "blocked-until-not-date",
        "blocked-until-past",
        "blocked-until-naive",
    ],
)
def test_block_request_validates_payload_without_mutation_or_audit(api_env, payload):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)

    response = client.post(
        _block_url(customer_id),
        json=payload,
        headers=_auth(auth, uuid4(), role="support"),
    )

    assert response.status_code == 422
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer is not None
        assert customer.status is AccountStatus.ACTIVE
        assert customer.block_reason is None
        assert customer.blocked_until is None
    assert _entries(testing_session, BLOCK_ACTION) == []


def test_block_reason_at_200_characters_after_trimming_is_accepted(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)
    reason = "x" * 200

    response = client.post(
        _block_url(customer_id),
        json={"reason": f"  {reason}  "},
        headers=_auth(auth, uuid4(), role="support"),
    )

    assert response.status_code == 200
    assert response.json()["block_reason"] == reason


def test_repeated_block_returns_conflict_without_overwriting_or_duplicate_audit(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)
    first_staff = uuid4()
    first_until = datetime.now(UTC) + timedelta(minutes=10)
    first = client.post(
        _block_url(customer_id),
        json={"reason": "first reason", "blocked_until": first_until.isoformat()},
        headers=_auth(auth, first_staff, role="support"),
    )
    assert first.status_code == 200

    second = client.post(
        _block_url(customer_id),
        json={"reason": "second reason"},
        headers=_auth(auth, uuid4(), role="admin"),
    )

    assert second.status_code == 409
    assert second.json() == {"detail": "account is already blocked"}
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer is not None
        assert customer.status is AccountStatus.BLOCKED
        assert customer.block_reason == "first reason"
        assert _utc(customer.blocked_until) == _utc(first_until)
    entries = _entries(testing_session, BLOCK_ACTION)
    assert len(entries) == 1
    assert entries[0].actor_id == first_staff
    assert entries[0].reason == "first reason"


def test_repeated_unblock_returns_conflict_without_duplicate_audit(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_blocked_customer(testing_session)
    first = client.post(
        _unblock_url(customer_id),
        headers=_auth(auth, uuid4(), role="support"),
    )
    assert first.status_code == 200

    second = client.post(
        _unblock_url(customer_id),
        headers=_auth(auth, uuid4(), role="admin"),
    )

    assert second.status_code == 409
    assert second.json() == {"detail": "account is not blocked"}
    assert len(_entries(testing_session, UNBLOCK_ACTION)) == 1


def test_unblocking_an_active_account_returns_conflict_without_audit(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)

    response = client.post(
        _unblock_url(customer_id),
        headers=_auth(auth, uuid4(), role="support"),
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "account is not blocked"}
    assert _entries(testing_session, UNBLOCK_ACTION) == []


def test_expired_temporary_block_can_be_replaced_by_a_support_block(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_blocked_customer(
        testing_session,
        reason="old velocity block",
        blocked_until=datetime.now(UTC) - timedelta(minutes=1),
    )
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer is not None
        assert customer.is_blocked_at(datetime.now(UTC)) is False
    staff_id = uuid4()

    response = client.post(
        _block_url(customer_id),
        json={"reason": "new support block"},
        headers=_auth(auth, staff_id, role="support"),
    )

    assert response.status_code == 200
    assert response.json()["block_reason"] == "new support block"
    entries = _entries(testing_session, BLOCK_ACTION)
    assert len(entries) == 1
    assert entries[0].actor_id == staff_id
    assert entries[0].reason == "new support block"


def test_unblocking_an_expired_temporary_block_returns_conflict(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_blocked_customer(
        testing_session,
        reason="velocity threshold",
        blocked_until=datetime.now(UTC) - timedelta(minutes=1),
    )

    response = client.post(
        _unblock_url(customer_id),
        headers=_auth(auth, uuid4(), role="support"),
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "account is not blocked"}
    assert _entries(testing_session, UNBLOCK_ACTION) == []


def test_expired_temporary_block_no_longer_restricts_topup_or_verification(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_blocked_customer(
        testing_session,
        reason="velocity threshold",
        blocked_until=datetime.now(UTC) - timedelta(minutes=1),
    )
    headers = _auth(auth, customer_id, role="customer")

    top_up = client.post(
        "/wallet/top-ups/card",
        json={"amount": "100.00", "card_token": "ok-card"},
        headers={**headers, "Idempotency-Key": "expired-block-top-up"},
    )
    upgrade = client.post(
        "/accounts/me/verification-requests",
        json={"simulated_outcome": "approved"},
        headers=headers,
    )

    assert top_up.status_code == 201
    assert upgrade.status_code == 200
    assert upgrade.json()["verification_level"] == "VERIFIED"


def test_blocked_account_reads_work_but_topup_and_verification_are_rejected(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)
    staff_headers = _auth(auth, uuid4(), role="support")
    customer_headers = _auth(auth, customer_id, role="customer")
    blocked = client.post(
        _block_url(customer_id),
        json={"reason": "suspected fraud"},
        headers=staff_headers,
    )
    assert blocked.status_code == 200

    balance = client.get("/wallet/balance", headers=customer_headers)
    history = client.get("/wallet/transactions", headers=customer_headers)
    top_up = client.post(
        "/wallet/top-ups/card",
        json={"amount": "100.00", "card_token": "ok-card"},
        headers={**customer_headers, "Idempotency-Key": "blocked-top-up"},
    )
    upgrade = client.post(
        "/accounts/me/verification-requests",
        json={"simulated_outcome": "approved"},
        headers=customer_headers,
    )

    assert balance.status_code == 200
    assert history.status_code == 200
    assert top_up.status_code == 403
    assert top_up.json() == {"detail": "account blocked"}
    assert upgrade.status_code == 403
    assert upgrade.json() == {"detail": "account blocked"}
    assert _entries(testing_session, UPGRADE_ACTION) == []
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer is not None
        assert customer.status is AccountStatus.BLOCKED


def test_unblock_restores_topup_and_verification_operations(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)
    staff_headers = _auth(auth, uuid4(), role="support")
    customer_headers = _auth(auth, customer_id, role="customer")
    blocked = client.post(
        _block_url(customer_id),
        json={"reason": "suspected fraud"},
        headers=staff_headers,
    )
    assert blocked.status_code == 200
    denied_top_up = client.post(
        "/wallet/top-ups/card",
        json={"amount": "100.00", "card_token": "ok-card"},
        headers={**customer_headers, "Idempotency-Key": "blocked-before-unblock"},
    )
    assert denied_top_up.status_code == 403

    unblocked = client.post(_unblock_url(customer_id), headers=staff_headers)
    assert unblocked.status_code == 200
    top_up = client.post(
        "/wallet/top-ups/card",
        json={"amount": "100.00", "card_token": "ok-card"},
        headers={**customer_headers, "Idempotency-Key": "allowed-after-unblock"},
    )
    upgrade = client.post(
        "/accounts/me/verification-requests",
        json={"simulated_outcome": "approved"},
        headers=customer_headers,
    )

    assert top_up.status_code == 201
    assert upgrade.status_code == 200
    assert upgrade.json()["verification_level"] == "VERIFIED"
    assert len(_entries(testing_session, UNBLOCK_ACTION)) == 1


def test_route_rolls_back_account_change_when_audit_write_fails(api_env, monkeypatch):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)

    def fail_audit(*_args, **_kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr("app.accounts_wallet.service.record_audit", fail_audit)

    with pytest.raises(RuntimeError, match="audit unavailable"):
        client.post(
            _block_url(customer_id),
            json={"reason": "suspected fraud"},
            headers=_auth(auth, uuid4(), role="support"),
        )

    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer is not None
        assert customer.status is AccountStatus.ACTIVE
        assert customer.block_reason is None
        assert customer.blocked_until is None
    assert _entries(testing_session, BLOCK_ACTION) == []


def test_account_response_still_readable_by_support_after_block(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)
    staff_headers = _auth(auth, uuid4(), role="support")
    client.post(
        _block_url(customer_id),
        json={"reason": "suspected fraud"},
        headers=staff_headers,
    )

    response = client.get(f"/accounts/{customer_id}", headers=staff_headers)

    assert response.status_code == 200
    assert response.json()["status"] == "BLOCKED"
    with testing_session() as session:
        account = session.get(Account, customer_id)
        assert account is not None
        assert account.status is AccountStatus.BLOCKED
