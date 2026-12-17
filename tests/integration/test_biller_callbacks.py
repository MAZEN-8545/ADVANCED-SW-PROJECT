"""PostgreSQL tests for the unified TopUpNet callback endpoint."""

import logging
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.biller_integration.models import BillerCallback
from app.main import create_app
from app.payment_processing.config import PaymentRules
from app.payment_processing.contracts import PaymentPorts
from app.payment_processing.models import BillInquiry, Payment
from app.payment_processing.service import PaymentService
from app.payment_processing.state import PaymentStatus
from app.shared.audit import AuditEntry
from app.shared.db import Base

TOKEN = {"x-callback-token": "callback-test-only"}


class CallbackPorts:
    """Minimal transaction-aware owner ports for callback result settlement."""

    def __init__(self):
        self.captures = []
        self.releases = []
        self.settles = 0
        self.fail_settle = False

    def lock_payer(self, _session, _payer):
        pass

    def capture(self, _session, _payer, reference, total):
        self.captures.append((reference, total))

    def release(self, _session, _payer, reference, total):
        self.releases.append((reference, total))

    def settle(self, _session, _payer, _reference, _fee):
        if self.fail_settle:
            raise RuntimeError("fee ledger unavailable")
        self.settles += 1

    def reverse(self, _session, _payer, _reference, _fee, _approved_by):
        pass


class CallbackBillers:
    async def verify_callback(self, biller_code, headers, _body):
        return biller_code == "TOPUPNET" and headers.get("x-callback-token") == "callback-test-only"


@pytest.fixture
def pg_env():
    database_url = os.getenv("PAYLINK_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set PAYLINK_TEST_DATABASE_URL to run PostgreSQL callback tests")
    schema = f"callback_test_{uuid4().hex}"
    admin = create_engine(database_url)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(database_url, connect_args={"options": f"-csearch_path={schema}"})
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    try:
        Base.metadata.create_all(engine)
        yield engine, sessions
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.fixture
def callback_env(pg_env):
    engine, sessions = pg_env
    ports = CallbackPorts()
    billers = CallbackBillers()
    payment_ports = PaymentPorts(
        auth=None,
        catalog=None,
        wallet=ports,
        fraud=None,
        fees=ports,
        billers=billers,
        notifications=None,
    )
    service = PaymentService(sessions, payment_ports, PaymentRules.load())
    return SimpleNamespace(
        engine=engine,
        sessions=sessions,
        ports=ports,
        service=service,
    )


@pytest.fixture
def callback_client(callback_env):
    app = create_app(callback_env.service)
    return AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://paylink.test",
    )


def payload(reference, status="SUCCESS", biller_reference="TOP-8001"):
    return {
        "paylink_reference": str(reference),
        "biller_reference": biller_reference,
        "status": status,
        "completed_at": "2026-12-16T12:00:00Z",
    }


def seed_payment(sessions, *, biller_code="TOPUPNET", biller_reference="TOP-8001"):
    reference = uuid4()
    inquiry_reference = uuid4()
    now = datetime.now(UTC)
    with sessions.begin() as session:
        session.add(
            BillInquiry(
                reference=inquiry_reference,
                payer_id=uuid4(),
                service_id="mobile_topup",
                biller_code=biller_code,
                customer_identifier="01000000001",
                fields={},
                customer_sets_amount=True,
                amount=Decimal("100.00"),
                fee=Decimal("2.50"),
                commission=Decimal("1.00"),
                expires_at=now + timedelta(minutes=10),
            )
        )
        session.add(
            Payment(
                reference=reference,
                payer_id=uuid4(),
                inquiry_reference=inquiry_reference,
                idempotency_key=f"key-{reference}",
                biller_code=biller_code,
                biller_reference=biller_reference,
                amount=Decimal("100.00"),
                fee=Decimal("2.50"),
                commission=Decimal("1.00"),
                status=PaymentStatus.SENT_TO_BILLER,
                created_at=now,
                updated_at=now,
                query_attempts=0,
            )
        )
    return reference


def count(engine, model=BillerCallback):
    with engine.connect() as connection:
        return connection.scalar(select(func.count()).select_from(model))


def payment_status(sessions, reference):
    with sessions() as session:
        return session.get(Payment, reference).status


@pytest.mark.asyncio
async def test_first_callback_is_applied_once(callback_env, callback_client):
    env = callback_env
    reference = seed_payment(env.sessions)
    async with callback_client as client:
        response = await client.post(
            "/api/callbacks/topupnet", json=payload(reference), headers=TOKEN
        )

    assert response.status_code == 200
    assert response.json() == {"result": "APPLIED"}
    assert payment_status(env.sessions, reference) == PaymentStatus.COMPLETED
    assert len(env.ports.captures) == 1
    assert env.ports.captures[0][0] == reference
    assert env.ports.settles == 1
    assert count(env.engine) == 1
    with env.sessions() as session:
        row = session.scalar(select(BillerCallback))
        assert row.biller == "TOPUPNET"
        assert row.paylink_reference == str(reference)
        assert row.payload["completed_at"] == "2026-12-16T12:00:00Z"
        assert session.scalar(select(func.count()).select_from(AuditEntry)) > 0


@pytest.mark.asyncio
async def test_uuid_reference_format_variants_apply_to_the_payment(
    callback_env, callback_client
):
    env = callback_env
    reference = seed_payment(env.sessions)
    uppercase = str(reference).upper()
    async with callback_client as client:
        response = await client.post(
            "/api/callbacks/topupnet", json=payload(uppercase), headers=TOKEN
        )

    assert response.status_code == 200
    assert response.json() == {"result": "APPLIED"}
    assert payment_status(env.sessions, reference) == PaymentStatus.COMPLETED
    with env.sessions() as session:
        row = session.scalar(select(BillerCallback))
        assert row.paylink_reference == uppercase


@pytest.mark.asyncio
async def test_unauthenticated_callback_is_rejected(callback_env, callback_client):
    env = callback_env
    reference = seed_payment(env.sessions)
    async with callback_client as client:
        response = await client.post("/api/callbacks/topupnet", json=payload(reference))

    assert response.status_code == 401
    assert payment_status(env.sessions, reference) == PaymentStatus.SENT_TO_BILLER
    assert count(env.engine) == 0


@pytest.mark.asyncio
async def test_duplicate_is_ignored_logged_and_counted(callback_env, callback_client, caplog):
    env = callback_env
    reference = seed_payment(env.sessions)
    async with callback_client as client:
        first = await client.post(
            "/api/callbacks/topupnet", json=payload(reference), headers=TOKEN
        )
        with caplog.at_level(logging.INFO):
            second = await client.post(
                "/api/callbacks/topupnet", json=payload(reference), headers=TOKEN
            )

    assert first.json() == {"result": "APPLIED"}
    assert second.status_code == 200
    assert second.json() == {"result": "DUPLICATE_IGNORED"}
    assert "Duplicate callback ignored" in caplog.text
    assert len(env.ports.captures) == 1
    assert env.ports.settles == 1
    assert count(env.engine) == 1
    with env.sessions() as session:
        row = session.scalar(select(BillerCallback))
        assert row.duplicate_count == 1
    assert payment_status(env.sessions, reference) == PaymentStatus.COMPLETED


@pytest.mark.asyncio
async def test_conflicting_status_is_not_applied(callback_env, callback_client, caplog):
    env = callback_env
    reference = seed_payment(env.sessions)
    async with callback_client as client:
        first = await client.post(
            "/api/callbacks/topupnet",
            json=payload(reference, status="SUCCESS"),
            headers=TOKEN,
        )
        with caplog.at_level(logging.ERROR):
            conflict = await client.post(
                "/api/callbacks/topupnet",
                json=payload(reference, status="FAILED"),
                headers=TOKEN,
            )

    assert first.json() == {"result": "APPLIED"}
    assert conflict.status_code == 200
    assert conflict.json() == {"result": "DUPLICATE_IGNORED"}
    assert "Conflicting callback status" in caplog.text
    assert len(env.ports.captures) == 1
    assert env.ports.releases == []
    assert count(env.engine) == 1
    assert payment_status(env.sessions, reference) == PaymentStatus.COMPLETED


@pytest.mark.asyncio
async def test_unknown_payment_is_recorded(callback_env, callback_client, caplog):
    env = callback_env
    reference = uuid4()
    async with callback_client as client:
        with caplog.at_level(logging.WARNING):
            response = await client.post(
                "/api/callbacks/topupnet", json=payload(reference), headers=TOKEN
            )

    assert response.status_code == 200
    assert response.json() == {"result": "RECORDED_PAYMENT_NOT_FOUND"}
    assert "Callback payment not found" in caplog.text
    assert count(env.engine) == 1
    assert env.ports.captures == []


@pytest.mark.asyncio
async def test_invalid_payload_returns_422_after_authentication(callback_env, callback_client):
    env = callback_env
    reference = seed_payment(env.sessions)
    async with callback_client as client:
        invalid = await client.post(
            "/api/callbacks/topupnet",
            json=payload(reference, status="PENDING"),
            headers=TOKEN,
        )
        unauthenticated = await client.post(
            "/api/callbacks/topupnet", json=payload(reference, status="PENDING")
        )

    assert invalid.status_code == 422
    assert unauthenticated.status_code == 401
    assert count(env.engine) == 0
    assert payment_status(env.sessions, reference) == PaymentStatus.SENT_TO_BILLER


@pytest.mark.asyncio
async def test_malformed_json_payload_returns_422_after_authentication(
    callback_env, callback_client
):
    env = callback_env
    reference = seed_payment(env.sessions)
    async with callback_client as client:
        response = await client.post(
            "/api/callbacks/topupnet",
            content=b'{"paylink_reference":',
            headers={**TOKEN, "content-type": "application/json"},
        )
        non_finite = await client.post(
            "/api/callbacks/topupnet",
            content=(
                f'{{"paylink_reference":"{reference}","biller_reference":"TOP-8001",'
                '"status":"SUCCESS","extra":NaN}'
            ).encode(),
            headers={**TOKEN, "content-type": "application/json"},
        )

    assert response.status_code == 422
    assert non_finite.status_code == 422
    assert count(env.engine) == 0
    assert payment_status(env.sessions, reference) == PaymentStatus.SENT_TO_BILLER


@pytest.mark.asyncio
async def test_mismatched_biller_reference_returns_409_and_rolls_back(
    callback_env, callback_client
):
    env = callback_env
    reference = seed_payment(env.sessions)
    async with callback_client as client:
        response = await client.post(
            "/api/callbacks/topupnet",
            json=payload(reference, biller_reference="TOP-9999"),
            headers=TOKEN,
        )

    assert response.status_code == 409
    assert count(env.engine) == 0
    assert payment_status(env.sessions, reference) == PaymentStatus.SENT_TO_BILLER


@pytest.mark.asyncio
async def test_failure_inside_apply_rolls_back_insert(callback_env, callback_client):
    env = callback_env
    reference = seed_payment(env.sessions)
    env.ports.fail_settle = True
    async with callback_client as client:
        response = await client.post(
            "/api/callbacks/topupnet", json=payload(reference), headers=TOKEN
        )
        assert response.status_code == 500
        assert count(env.engine) == 0
        assert payment_status(env.sessions, reference) == PaymentStatus.SENT_TO_BILLER

        # A retry after the transient failure still applies because the insert rolled back.
        env.ports.fail_settle = False
        retry = await client.post(
            "/api/callbacks/topupnet", json=payload(reference), headers=TOKEN
        )
        assert retry.status_code == 200
        assert retry.json() == {"result": "APPLIED"}
        assert count(env.engine) == 1
        assert payment_status(env.sessions, reference) == PaymentStatus.COMPLETED
