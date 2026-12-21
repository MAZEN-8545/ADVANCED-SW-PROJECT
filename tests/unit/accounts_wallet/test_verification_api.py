"""US-02: customer verification-level upgrade HTTP contract."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet import models  # noqa: F401  (register wallet tables)
from app.accounts_wallet.models import (
    Account,
    Customer,
    Platform,
    VerificationLevel,
)
from app.accounts_wallet.service import block_account, register_agent, register_customer
from app.main import create_app
from app.payment_processing.contracts import Principal
from app.shared.audit import AuditEntry
from app.shared.db import Base, get_session

ENDPOINT = "/accounts/me/verification-requests"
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


def _seed_customer(
    testing_session,
    *,
    phone="01000000401",
    verification_level: VerificationLevel | None = None,
) -> object:
    with testing_session() as session:
        customer, _wallet = register_customer(
            session,
            phone_number=phone,
            display_name="API Verify Customer",
            password="CorrectHorse1!",
        )
        if verification_level is not None:
            customer.verification_level = verification_level
        session.commit()
        return customer.id


def _auth(
    auth: FakeAuth,
    account_id,
    *,
    role: str = "customer",
    token: str = "customer-token",
) -> dict[str, str]:
    auth.principals[token] = Principal(account_id=account_id, role=role)
    return {"Authorization": f"Bearer {token}"}


def _payload(outcome: str = "approved") -> dict[str, str]:
    return {"simulated_outcome": outcome}


def _upgrade_entries(session) -> list[AuditEntry]:
    return list(
        session.scalars(
            select(AuditEntry).where(AuditEntry.action == UPGRADE_ACTION).order_by(AuditEntry.id)
        )
    )


def test_approved_request_returns_the_resulting_verified_level(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)

    response = client.post(
        ENDPOINT,
        json=_payload("approved"),
        headers=_auth(auth, customer_id),
    )

    assert response.status_code == 200
    assert response.json() == {
        "outcome": "approved",
        "verification_level": "VERIFIED",
        "reason": None,
    }


def test_rejected_request_returns_outcome_and_reason_without_mutation(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)

    response = client.post(
        ENDPOINT,
        json=_payload("rejected"),
        headers=_auth(auth, customer_id),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["outcome"] == "rejected"
    assert body["verification_level"] == "BASIC"
    assert isinstance(body["reason"], str)
    assert "simulated" in body["reason"].lower()
    assert "reject" in body["reason"].lower()

    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer is not None
        assert customer.verification_level is VerificationLevel.BASIC
        assert _upgrade_entries(session) == []


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer not-a-real-token"},
    ],
    ids=["missing", "invalid"],
)
def test_verification_request_requires_authentication(api_env, headers):
    client, testing_session, _auth_port = api_env
    customer_id = _seed_customer(testing_session)

    response = client.post(ENDPOINT, json=_payload("approved"), headers=headers)

    assert response.status_code == 401
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer.verification_level is VerificationLevel.BASIC
        assert _upgrade_entries(session) == []


@pytest.mark.parametrize("role", ["agent", "admin", "support", "platform"])
def test_non_customer_principal_is_forbidden(api_env, role):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)

    response = client.post(
        ENDPOINT,
        json=_payload("approved"),
        headers=_auth(auth, customer_id, role=role),
    )

    assert response.status_code == 403
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer.verification_level is VerificationLevel.BASIC
        assert _upgrade_entries(session) == []


@pytest.mark.parametrize("account_kind", ["agent", "platform"])
def test_customer_principal_cannot_upgrade_non_customer_account(api_env, account_kind):
    client, testing_session, auth = api_env
    with testing_session() as session:
        if account_kind == "agent":
            account, _wallet = register_agent(
                session,
                phone_number="01000000402",
                display_name="Shop Agent",
                terminal_code="AG-API-US02",
                shop_name="Shop",
                shop_address="1 Market Street",
                password="CorrectHorse1!",
            )
            expected_level = VerificationLevel.VERIFIED
        else:
            account = Platform(
                display_name="PayLink Platform",
                verification_level=VerificationLevel.BASIC,
            )
            session.add(account)
            expected_level = VerificationLevel.BASIC
        session.commit()
        account_id = account.id

    response = client.post(
        ENDPOINT,
        json=_payload("approved"),
        headers=_auth(auth, account_id, role="customer"),
    )

    assert response.status_code == 403
    with testing_session() as session:
        reloaded = session.get(Account, account_id)
        assert reloaded is not None
        assert reloaded.verification_level is expected_level
        assert _upgrade_entries(session) == []


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"simulated_outcome": "maybe"},
        {"simulated_outcome": "APPROVED"},
        {"simulated_outcome": None},
        {"simulated_outcome": "approved", "account_id": str(uuid4())},
        {"simulated_outcome": "approved", "actor_id": str(uuid4())},
        {"simulated_outcome": "approved", "role": "customer"},
        {"simulated_outcome": "approved", "unexpected": "field"},
    ],
    ids=[
        "missing-outcome",
        "invalid-outcome",
        "wrong-case-outcome",
        "null-outcome",
        "account-id-forged",
        "actor-id-forged",
        "role-forged",
        "unexpected-field",
    ],
)
def test_verification_request_validates_payload(api_env, payload):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)

    response = client.post(
        ENDPOINT,
        json=payload,
        headers=_auth(auth, customer_id),
    )

    assert response.status_code == 422
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer.verification_level is VerificationLevel.BASIC
        assert _upgrade_entries(session) == []


def test_customer_identity_is_derived_from_the_authenticated_principal(api_env):
    client, testing_session, auth = api_env
    first_id = _seed_customer(testing_session, phone="01000000403")
    second_id = _seed_customer(testing_session, phone="01000000404")

    response = client.post(
        ENDPOINT,
        json=_payload("approved"),
        headers=_auth(auth, second_id, token="second-customer"),
    )

    assert response.status_code == 200
    with testing_session() as session:
        first = session.get(Customer, first_id)
        second = session.get(Customer, second_id)
        assert first is not None and second is not None
        assert first.verification_level is VerificationLevel.BASIC
        assert second.verification_level is VerificationLevel.VERIFIED
        entries = _upgrade_entries(session)
        assert len(entries) == 1
        assert entries[0].actor_id == second_id


def test_route_commits_successful_state_and_audit_changes(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)

    response = client.post(
        ENDPOINT,
        json=_payload("approved"),
        headers=_auth(auth, customer_id),
    )

    assert response.status_code == 200
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer is not None
        assert customer.verification_level is VerificationLevel.VERIFIED
        entries = _upgrade_entries(session)
        assert len(entries) == 1
        entry = entries[0]
        assert entry.actor_id == customer_id
        assert entry.actor_role == "customer"
        assert entry.object_id == str(customer_id)
        assert entry.details["previous_level"] == "BASIC"
        assert entry.details["new_level"] == "VERIFIED"


def test_unknown_customer_account_returns_not_found(api_env):
    client, testing_session, auth = api_env

    response = client.post(
        ENDPOINT,
        json=_payload("approved"),
        headers=_auth(auth, uuid4()),
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "account not found"}
    with testing_session() as session:
        assert _upgrade_entries(session) == []


def test_route_rolls_back_upgrade_when_audit_write_fails(api_env, monkeypatch):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session, phone="01000000409")

    def fail_audit(*_args, **_kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr("app.accounts_wallet.service.record_audit", fail_audit)

    with pytest.raises(RuntimeError, match="audit unavailable"):
        client.post(
            ENDPOINT,
            json=_payload("approved"),
            headers=_auth(auth, customer_id),
        )

    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer is not None
        assert customer.verification_level is VerificationLevel.BASIC
        assert _upgrade_entries(session) == []


def test_blocked_customer_is_rejected_without_mutation_or_upgrade_audit(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(testing_session)
    with testing_session() as session:
        block_account(session, customer_id, reason="suspected fraud")
        session.commit()

    response = client.post(
        ENDPOINT,
        json=_payload("approved"),
        headers=_auth(auth, customer_id),
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "account blocked"}
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer.verification_level is VerificationLevel.BASIC
        assert _upgrade_entries(session) == []


def test_already_verified_customer_gets_idempotent_success_without_new_audit(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(
        testing_session,
        verification_level=VerificationLevel.VERIFIED,
    )

    response = client.post(
        ENDPOINT,
        json=_payload("approved"),
        headers=_auth(auth, customer_id),
    )

    assert response.status_code == 200
    assert response.json() == {
        "outcome": "approved",
        "verification_level": "VERIFIED",
        "reason": None,
    }
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer.verification_level is VerificationLevel.VERIFIED
        assert _upgrade_entries(session) == []


def test_already_verified_customer_is_idempotent_even_for_rejected_outcome(api_env):
    client, testing_session, auth = api_env
    customer_id = _seed_customer(
        testing_session,
        verification_level=VerificationLevel.VERIFIED,
    )

    response = client.post(
        ENDPOINT,
        json=_payload("rejected"),
        headers=_auth(auth, customer_id),
    )

    assert response.status_code == 200
    assert response.json() == {
        "outcome": "approved",
        "verification_level": "VERIFIED",
        "reason": None,
    }
    with testing_session() as session:
        customer = session.get(Customer, customer_id)
        assert customer.verification_level is VerificationLevel.VERIFIED
        assert _upgrade_entries(session) == []
