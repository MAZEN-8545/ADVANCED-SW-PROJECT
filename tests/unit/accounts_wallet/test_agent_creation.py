"""Agent account creation (US-38): domain service and admin HTTP API."""

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet import models  # noqa: F401  (register wallet tables)
from app.accounts_wallet.errors import (
    PhoneAlreadyRegisteredError,
    TerminalCodeAlreadyRegisteredError,
    WalletError,
)
from app.accounts_wallet.models import (
    Account,
    AccountKind,
    AccountStatus,
    Agent,
    LedgerEntry,
    VerificationLevel,
    Wallet,
)
from app.accounts_wallet.service import register_agent, register_customer
from app.main import create_app
from app.payment_processing.contracts import Principal
from app.shared.audit import AuditEntry
from app.shared.db import Base, get_session


class FakeAuth:
    def __init__(self) -> None:
        self.principals: dict[str, Principal] = {}

    def authenticate(self, token: str) -> Principal | None:
        return self.principals.get(token)


def _agent_kwargs(**overrides):
    values = {
        "phone_number": "01100000001",
        "password": "CorrectHorse1!",
        "display_name": "Shop Owner",
        "terminal_code": "AG-0001",
        "shop_name": "El Nasr Market",
        "shop_address": "12 Nile Street, Cairo",
    }
    values.update(overrides)
    return values


def test_register_agent_creates_verified_agent_with_empty_egp_wallet(db_session):
    agent, wallet = register_agent(db_session, **_agent_kwargs())

    assert agent.kind is AccountKind.AGENT
    assert agent.status is AccountStatus.ACTIVE
    assert agent.verification_level is VerificationLevel.VERIFIED
    assert agent.terminal_code == "AG-0001"
    assert agent.shop_name == "El Nasr Market"
    assert agent.shop_address == "12 Nile Street, Cairo"
    assert wallet.account_id == agent.id
    assert wallet.currency == "EGP"
    assert db_session.scalar(select(func.count()).select_from(Wallet)) == 1
    assert db_session.scalar(select(func.count()).select_from(LedgerEntry)) == 0


def test_register_agent_trims_shop_details(db_session):
    agent, _ = register_agent(
        db_session,
        **_agent_kwargs(
            phone_number="01100000002",
            display_name="  Shop Owner  ",
            terminal_code="  AG-0002  ",
            shop_name="  El Nasr Market  ",
            shop_address="  12 Nile Street  ",
        ),
    )

    assert agent.phone_number == "01100000002"
    assert agent.display_name == "Shop Owner"
    assert agent.terminal_code == "AG-0002"
    assert agent.shop_name == "El Nasr Market"
    assert agent.shop_address == "12 Nile Street"


def test_register_agent_rejects_phone_already_used_by_a_customer(db_session):
    register_customer(
        db_session,
        phone_number="01100000003",
        display_name="Existing Customer",
        password="CorrectHorse1!",
    )

    with pytest.raises(PhoneAlreadyRegisteredError, match="phone already registered"):
        register_agent(db_session, **_agent_kwargs(phone_number="01100000003"))

    assert db_session.scalar(select(func.count()).select_from(Account)) == 1
    assert db_session.scalar(select(func.count()).select_from(Wallet)) == 1


def test_register_agent_rejects_duplicate_terminal_code(db_session):
    register_agent(db_session, **_agent_kwargs(phone_number="01100000004", terminal_code="AG-X"))

    with pytest.raises(
        TerminalCodeAlreadyRegisteredError, match="terminal code already registered"
    ):
        register_agent(
            db_session,
            **_agent_kwargs(phone_number="01100000005", terminal_code="AG-X"),
        )

    assert db_session.scalar(select(func.count()).select_from(Agent)) == 1
    assert db_session.scalar(select(func.count()).select_from(Wallet)) == 1


def test_database_rejects_agent_without_shop_details(db_session):
    agent = Agent(
        display_name="No Shop",
        phone_number="01100000006",
        terminal_code="AG-0006",
        shop_name=None,
        shop_address="Somewhere",
        verification_level=VerificationLevel.VERIFIED,
    )
    db_session.add(agent)

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_database_rejects_duplicate_terminal_code(db_session):
    register_agent(db_session, **_agent_kwargs(phone_number="01100000007", terminal_code="AG-DUP"))
    duplicate = Agent(
        display_name="Duplicate",
        phone_number="01100000008",
        terminal_code="AG-DUP",
        shop_name="Shop",
        shop_address="Address",
        verification_level=VerificationLevel.VERIFIED,
    )
    db_session.add(duplicate)

    with pytest.raises(IntegrityError):
        db_session.flush()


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


def _auth(auth, token: str, role: str = "admin") -> str:
    auth.principals[token] = Principal(account_id=uuid4(), role=role)
    return token


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _payload(**overrides):
    values = {
        "phone_number": "01100000101",
        "password": "CorrectHorse1!",
        "display_name": "Shop Owner",
        "terminal_code": "AG-API-1",
        "shop_name": "El Nasr Market",
        "shop_address": "12 Nile Street, Cairo",
    }
    values.update(overrides)
    return values


def test_admin_can_create_an_agent(api_env):
    client, testing_session, auth = api_env

    response = client.post(
        "/accounts/agents",
        json=_payload(),
        headers=_headers(_auth(auth, "admin-token")),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["kind"] == "AGENT"
    assert body["status"] == "ACTIVE"
    assert body["verification_level"] == "VERIFIED"
    assert body["phone_number"] == "01100000101"
    assert body["terminal_code"] == "AG-API-1"
    assert body["shop_name"] == "El Nasr Market"
    assert body["shop_address"] == "12 Nile Street, Cairo"

    with testing_session() as session:
        agent = session.scalar(select(Agent))
        wallet = session.scalar(select(Wallet))
        assert agent is not None
        assert str(agent.id) == body["id"]
        assert wallet is not None
        assert wallet.account_id == agent.id
        assert session.scalar(select(func.count()).select_from(LedgerEntry)) == 0


def test_admin_agent_creation_audit_records_the_admin_actor(api_env):
    client, testing_session, auth = api_env
    admin_id = uuid4()
    auth.principals["admin-audit"] = Principal(account_id=admin_id, role="admin")

    response = client.post(
        "/accounts/agents",
        json=_payload(),
        headers=_headers("admin-audit"),
    )

    assert response.status_code == 201
    with testing_session() as session:
        entry = session.scalar(select(AuditEntry).where(AuditEntry.action == "AGENT_CREATED"))
        assert entry is not None
        assert entry.actor_id == admin_id
        assert entry.actor_role == "admin"
        assert entry.object_id == response.json()["id"]


def test_customer_cannot_create_an_agent(api_env):
    client, testing_session, auth = api_env

    response = client.post(
        "/accounts/agents",
        json=_payload(),
        headers=_headers(_auth(auth, "customer-token", role="customer")),
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "admin role required"}
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(Account)) == 0


def test_agent_creation_requires_authentication(api_env):
    client, _, _ = api_env

    response = client.post("/accounts/agents", json=_payload())

    assert response.status_code == 401


def test_agent_creation_rejects_duplicate_phone(api_env):
    client, testing_session, auth = api_env
    token = _auth(auth, "admin-dup-phone")
    first = client.post("/accounts/agents", json=_payload(), headers=_headers(token))
    assert first.status_code == 201

    second = client.post(
        "/accounts/agents",
        json=_payload(terminal_code="AG-API-2"),
        headers=_headers(token),
    )

    assert second.status_code == 409
    assert second.json() == {"detail": "phone already registered"}
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(Agent)) == 1


def test_agent_creation_rejects_duplicate_terminal_code(api_env):
    client, testing_session, auth = api_env
    token = _auth(auth, "admin-dup-terminal")
    first = client.post("/accounts/agents", json=_payload(), headers=_headers(token))
    assert first.status_code == 201

    second = client.post(
        "/accounts/agents",
        json=_payload(phone_number="01100000102"),
        headers=_headers(token),
    )

    assert second.status_code == 409
    assert second.json() == {"detail": "terminal code already registered"}
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(Agent)) == 1


@pytest.mark.parametrize(
    "payload",
    [
        _payload(terminal_code=""),
        _payload(shop_name="   "),
        _payload(shop_address=""),
        _payload(terminal_code="T" * 31),
        {**_payload(), "unexpected": "field"},
        {key: value for key, value in _payload().items() if key != "shop_name"},
    ],
    ids=[
        "empty-terminal",
        "blank-shop",
        "empty-address",
        "long-terminal",
        "extra-field",
        "missing-shop",
    ],
)
def test_agent_creation_validates_input(api_env, payload):
    client, testing_session, auth = api_env

    response = client.post(
        "/accounts/agents",
        json=payload,
        headers=_headers(_auth(auth, "admin-invalid")),
    )

    assert response.status_code == 422
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(Account)) == 0


def test_agent_service_errors_stay_wallet_domain_errors(db_session):
    register_agent(db_session, **_agent_kwargs(phone_number="01100000009", terminal_code="AG-E"))

    with pytest.raises(WalletError):
        register_agent(
            db_session,
            **_agent_kwargs(phone_number="01100000010", terminal_code="AG-E"),
        )


def test_concurrent_duplicate_phone_is_translated_and_session_stays_usable(db_session, monkeypatch):
    register_agent(db_session, **_agent_kwargs(phone_number="01100000031", terminal_code="AG-31"))
    original_scalar = db_session.scalar
    checks = 0

    def miss_the_existing_phone_once(statement, *args, **kwargs):
        nonlocal checks
        checks += 1
        if checks == 1:
            return None
        return original_scalar(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "scalar", miss_the_existing_phone_once)

    with pytest.raises(PhoneAlreadyRegisteredError, match="phone already registered"):
        register_agent(
            db_session,
            **_agent_kwargs(phone_number="01100000031", terminal_code="AG-32"),
        )

    assert checks == 3
    assert db_session.scalar(select(func.count()).select_from(Account)) == 1
    assert db_session.scalar(select(func.count()).select_from(Wallet)) == 1

    agent, wallet = register_agent(
        db_session,
        **_agent_kwargs(phone_number="01100000033", terminal_code="AG-33"),
    )
    assert agent.phone_number == "01100000033"
    assert wallet.account_id == agent.id


def test_agent_registration_does_not_commit_caller_session(db_session):
    register_agent(
        db_session,
        **_agent_kwargs(phone_number="01100000034", terminal_code="AG-34"),
    )

    assert db_session.in_transaction()
    assert db_session.scalar(select(func.count()).select_from(Account)) == 1
    assert db_session.scalar(select(func.count()).select_from(Wallet)) == 1

    db_session.rollback()

    assert db_session.scalar(select(func.count()).select_from(Account)) == 0
    assert db_session.scalar(select(func.count()).select_from(Wallet)) == 0
