"""PostgreSQL/HTTP tests with transaction-aware doubles for team-owned modules."""

import asyncio
import os
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from random import Random
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.biller_integration.adapters.aquaco import AquaCoAdapter
from app.biller_integration.adapters.electroco import ElectroCoAdapter
from app.biller_integration.base import BillerResult, BillerStatus
from app.biller_integration.config import load_config
from app.biller_integration.gateway import BillerGateway
from app.fees_commissions.cache import FeeConfigCache
from app.fees_commissions.repository import FeeConfigRepository
from app.fees_commissions.service import ConfiguredFeeService
from app.main import create_app
from app.payment_processing.config import PaymentRules
from app.payment_processing.contracts import (
    InquiryRefused,
    PayableService,
    PaymentError,
    PaymentFee,
    PaymentPorts,
    Principal,
)
from app.payment_processing.models import NotificationOutbox, Payment, RefundRequest
from app.payment_processing.retries import PaymentWorker, RequeryPayment
from app.payment_processing.service import PaymentService
from app.shared.db import Base
from mock_billers.aquaco.main import create_app as aquaco_app
from mock_billers.electroco.main import create_app as electroco_app

CUSTOMER = Principal(UUID(int=1), "customer")
AGENT = Principal(UUID(int=2), "agent")
SUPPORT = Principal(UUID(int=3), "support")
ADMIN = Principal(UUID(int=4), "admin")
SUCCESS = BillerStatus.SUCCESS
FAILED = BillerStatus.FAILED
PENDING = BillerStatus.PENDING
UNKNOWN = BillerStatus.UNKNOWN
LEDGER_AUDIT = {
    "HOLD": "PAYMENT_FUNDS_HELD",
    "CAPTURE": "PAYMENT_COMPLETED",
    "RELEASE": "PAYMENT_REFUNDED",
    "REFUND": "REFUND_APPROVED",
    "FEE": "PAYMENT_COMPLETED",
    "COMMISSION": "PAYMENT_COMPLETED",
    "FEE_REVERSAL": "REFUND_APPROVED",
    "COMMISSION_REVERSAL": "REFUND_APPROVED",
}


class TestPorts:
    """Explicit test-only implementations with the same transaction seams as real owners."""

    __test__ = False

    def __init__(self):
        self.available = True
        self.reject = None
        self.notifications_down = False
        self.fee_reverse_down = False

    def authenticate(self, token):
        return {p.role: p for p in (CUSTOMER, AGENT, SUPPORT, ADMIN)}.get(token)

    def payable(self, _session, service_id, fields):
        if not self.available:
            raise PaymentError(409, "biller unavailable")
        if "number" not in fields:
            raise PaymentError(422, "number is required")
        return PayableService(
            service_id, service_id.upper(), fields["number"], service_id == "topupnet"
        )

    def rejection_reason(self, _session, _payer, _reference, _amount):
        return self.reject

    def lock_payer(self, session, payer):
        session.execute(
            text("SELECT id FROM test_wallets WHERE id=:payer FOR UPDATE"), {"payer": payer}
        ).scalar_one()

    def balance(self, session, payer):
        return tuple(
            session.execute(
                text("""
            SELECT COALESCE(sum(available), 0), COALESCE(sum(held), 0)
            FROM test_ledger WHERE payer=:payer
        """),
                {"payer": payer},
            ).one()
        )

    def ledger(self, session, payer, reference, kind, available=0, held=0):
        session.execute(
            text("""
            INSERT INTO test_ledger (payer, reference, kind, available, held)
            VALUES (:payer, :reference, :kind, :available, :held)
        """),
            {
                "payer": payer,
                "reference": reference,
                "kind": kind,
                "available": available,
                "held": held,
            },
        )

    def hold(self, session, payer, reference, total):
        if self.balance(session, payer)[0] < total:
            return False
        self.ledger(session, payer, reference, "HOLD", -total, total)
        return True

    def capture(self, session, payer, reference, total):
        self.ledger(session, payer, reference, "CAPTURE", held=-total)

    def release(self, session, payer, reference, total):
        self.ledger(session, payer, reference, "RELEASE", total, -total)

    def credit_refund(self, session, payer, reference, total, _approved_by):
        self.ledger(session, payer, reference, "REFUND", total)

    def history(self, session, reference):
        return [
            dict(row)
            for row in session.execute(
                text("""
            SELECT kind, available, held FROM test_ledger WHERE reference=:reference ORDER BY id
        """),
                {"reference": reference},
            ).mappings()
        ]

    def quote(self, _session, _service, _amount, payer):
        return PaymentFee(Decimal("2.50"), Decimal("1.00") if payer == AGENT else Decimal("0"))

    def settle(self, session, payer, reference, fee):
        self.ledger(session, payer, reference, "FEE")
        if fee.commission:
            self.ledger(session, payer, reference, "COMMISSION", fee.commission)

    def reverse(self, session, payer, reference, fee, _approved_by):
        if self.fee_reverse_down:
            raise RuntimeError("fee ledger unavailable")
        self.ledger(session, payer, reference, "FEE_REVERSAL")
        if fee.commission:
            self.ledger(session, payer, reference, "COMMISSION_REVERSAL", -fee.commission)

    def enqueue(self, session, notice):
        session.execute(
            text("""
            INSERT INTO test_notifications (id, reference, kind) VALUES (:id, :reference, :kind)
        """),
            {"id": notice.id, "reference": notice.reference, "kind": notice.kind},
        )
        if self.notifications_down:
            raise RuntimeError("notification queue unavailable")

    def notification_history(self, session, reference):
        return [
            dict(row)
            for row in session.execute(
                text("""
            SELECT id, kind FROM test_notifications WHERE reference=:reference
        """),
                {"reference": reference},
            ).mappings()
        ]


class ScriptedBiller:
    def __init__(self):
        self.amount = Decimal("350.00")
        self.pay_status = SUCCESS
        self.query_status_value = UNKNOWN
        self.calls = []
        self.queries = []
        self.entered = asyncio.Event()
        self.allow_response = asyncio.Event()
        self.allow_response.set()
        self.query_entered = asyncio.Event()
        self.allow_query = asyncio.Event()
        self.allow_query.set()
        self.inquiry_barrier = None

    async def inquire(self, _service):
        if self.inquiry_barrier:
            await self.inquiry_barrier.wait()
        if self.amount is None:
            raise InquiryRefused("meter not found")
        return self.amount

    async def pay(self, _code, request):
        self.calls.append(request)
        self.entered.set()
        await self.allow_response.wait()
        return BillerResult(
            request.payment_ref, self.pay_status, "bill-1", reason="biller response"
        )

    async def query_status(self, _code, reference):
        self.queries.append(reference)
        self.query_entered.set()
        await self.allow_query.wait()
        return BillerResult(reference, self.query_status_value, "bill-1")

    async def verify_callback(self, _code, headers, _body):
        return headers.get("x-mock-token") == "callback-test-only"


@pytest.fixture
def payment_env():
    database_url = os.getenv("PAYLINK_TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not database_url:
        pytest.skip("Set PAYLINK_TEST_DATABASE_URL to run PostgreSQL payment integration tests")
    schema = f"payment_test_{uuid4().hex}"
    admin = create_engine(database_url)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(database_url, connect_args={"options": f"-csearch_path={schema}"})
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    try:
        Base.metadata.create_all(engine)
        ports = TestPorts()
        with sessions.begin() as session:
            session.execute(text("CREATE TABLE test_wallets (id UUID PRIMARY KEY)"))
            session.execute(
                text("""
                CREATE TABLE test_ledger (id BIGSERIAL PRIMARY KEY, payer UUID, reference UUID,
                    kind TEXT, available NUMERIC(14,2), held NUMERIC(14,2))
            """)
            )
            session.execute(
                text("""
                CREATE TABLE test_notifications (id UUID PRIMARY KEY, reference UUID, kind TEXT)
            """)
            )
            for payer in (CUSTOMER, AGENT):
                session.execute(
                    text("INSERT INTO test_wallets VALUES (:id)"), {"id": payer.account_id}
                )
                ports.ledger(session, payer.account_id, None, "TOPUP", Decimal("400.00"))
        clock = SimpleNamespace(now=datetime(2026, 12, 6, 12, tzinfo=UTC))
        biller = ScriptedBiller()
        rules = PaymentRules.load()
        notifications = SimpleNamespace(enqueue=ports.enqueue, history=ports.notification_history)
        service = PaymentService(
            sessions,
            PaymentPorts(ports, ports, ports, ports, ports, biller, notifications),
            rules,
            lambda: clock.now,
        )
        yield SimpleNamespace(
            service=service,
            sessions=sessions,
            ports=ports,
            clock=clock,
            biller=biller,
            worker=PaymentWorker(service),
        )
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.fixture
def payment_client(payment_env):
    return AsyncClient(
        transport=ASGITransport(app=create_app(payment_env.service)), base_url="http://paylink.test"
    )


def auth(role):
    return {"Authorization": f"Bearer {role}"}


async def quote(client, role="customer", service="electroco", **kwargs):
    return await client.post(
        "/api/payments/inquiries",
        headers=auth(role),
        json={
            "service_id": service,
            "fields": {"number": "12345678"},
            **kwargs,
        },
    )


async def pay(client, inquiry, key="pay-1", role="customer"):
    return await client.post(
        "/api/payments",
        headers={**auth(role), "Idempotency-Key": key},
        json={"inquiry_reference": inquiry},
    )


def balance(env, payer=CUSTOMER):
    with env.sessions() as session:
        return env.ports.balance(session, payer.account_id)


def use_aquaco_mock(env, monkeypatch, transport):
    adapter = AquaCoAdapter("http://mock", transport=transport)
    pay_requests = []

    async def inquire(service):
        return await adapter.inquire(service)

    async def pay(_code, request):
        pay_requests.append(request)
        return await adapter.pay(request)

    monkeypatch.setattr(env.biller, "inquire", inquire)
    monkeypatch.setattr(env.biller, "pay", pay)
    return pay_requests


def events(client, reference):
    return client.get(f"/api/payments/{reference}/events", headers=auth("customer"))


@pytest.mark.asyncio
async def test_hard_case_1_concurrent_identical_requests_return_same_payment(
    payment_env, payment_client
):
    env = payment_env
    async with payment_client as client:
        inquiry = (await quote(client)).json()["reference"]
        # Ensure both requests passed the fast replay check before reservation.
        env.biller.inquiry_barrier = asyncio.Barrier(2)
        env.biller.allow_response.clear()
        requests = [asyncio.create_task(pay(client, inquiry)) for _ in range(2)]
        try:
            done, _ = await asyncio.wait(requests, timeout=4, return_when=asyncio.FIRST_COMPLETED)
            assert len(done) == 1
            interim = done.pop().result().json()
            assert interim["status"] in {"FundsHeld", "SentToBiller"}
            await asyncio.wait_for(env.biller.entered.wait(), 2)
            assert balance(env) == (Decimal("47.50"), Decimal("352.50"))
        finally:
            env.biller.allow_response.set()
        responses = await asyncio.gather(*requests)
        assert all(response.status_code == 200 for response in responses)
        assert {response.json()["reference"] for response in responses} == {interim["reference"]}
        assert (await pay(client, inquiry)).json()["status"] == "Completed"
        assert (await pay(client, str(uuid4()))).status_code == 409
        assert (await pay(client, inquiry, role="agent")).status_code == 404
    assert len(env.biller.calls) == 1
    with env.sessions() as session:
        assert session.scalar(select(func.count()).select_from(Payment)) == 1
    assert balance(env) == (Decimal("47.50"), Decimal("0.00"))


@pytest.mark.asyncio
async def test_distinct_keys_serialize_wallet_holds(payment_env, payment_client):
    async with payment_client as client:
        inquiry = (await quote(client)).json()["reference"]
        responses = await asyncio.gather(pay(client, inquiry, "one"), pay(client, inquiry, "two"))
    outcomes = {response.json()["status"]: response.json()["reason"] for response in responses}
    assert outcomes == {"Completed": "biller confirmed", "Rejected": "insufficient funds"}
    assert len(payment_env.biller.calls) == 1
    assert balance(payment_env) == (Decimal("47.50"), Decimal("0.00"))


@pytest.mark.asyncio
async def test_1000_randomized_concurrent_and_duplicate_requests(payment_env, payment_client):
    env = payment_env
    keys = [f"key-{idx}" for idx in range(200)] * 5
    Random(2026).shuffle(keys)
    async with payment_client as client:
        inquiry = (await quote(client, service="topupnet", amount="5.00")).json()["reference"]
        references_by_key = defaultdict(set)
        for start in range(0, len(keys), 25):
            batch = keys[start : start + 25]
            responses = await asyncio.gather(*(pay(client, inquiry, key) for key in batch))
            for key, response in zip(batch, responses, strict=True):
                assert response.status_code == 200
                references_by_key[key].add(response.json()["reference"])
    assert all(len(references) == 1 for references in references_by_key.values())
    with env.sessions() as session:
        counts = dict(
            session.execute(select(Payment.status, func.count()).group_by(Payment.status)).all()
        )
        ledger_counts = dict(
            session.execute(text("SELECT kind, count(*) FROM test_ledger GROUP BY kind")).all()
        )
        smallest_balance = session.execute(
            text("""
            SELECT min(available) FROM (
                SELECT sum(available) OVER (ORDER BY id) AS available
                FROM test_ledger WHERE payer=:payer
            ) AS running_balance
        """),
            {"payer": CUSTOMER.account_id},
        ).scalar_one()
    assert counts == {"Completed": 53, "Rejected": 147}
    assert ledger_counts == {"TOPUP": 2, "HOLD": 53, "CAPTURE": 53, "FEE": 53}
    assert len({request.payment_ref for request in env.biller.calls}) == len(env.biller.calls) == 53
    assert smallest_balance == Decimal("2.50")
    assert balance(env) == (Decimal("2.50"), Decimal("0.00"))


@pytest.mark.asyncio
async def test_hard_case_2_electroco_12_second_payment_is_unknown(
    payment_env, payment_client, monkeypatch
):
    env = payment_env
    transport = ASGITransport(app=electroco_app())
    adapter = ElectroCoAdapter("http://mock", transport=transport)
    async with AsyncClient(transport=transport, base_url="http://mock") as mock:

        async def electroco_inquire(service):
            response = await mock.get(f"/v1/inquiries/{service.customer_identifier}")
            return Decimal(response.json()["bill_amount"])

        async def electroco_pay(_code, request):
            assert balance(env) == (Decimal("47.50"), Decimal("352.50"))
            control = await mock.post("/control/mode", json={"mode": "slow", "value": 12000})
            assert control.is_success
            return await adapter.pay(request)

        monkeypatch.setattr(env.biller, "inquire", electroco_inquire)
        monkeypatch.setattr(env.biller, "pay", electroco_pay)
        async with payment_client as client:
            inquiry = (await quote(client)).json()["reference"]
            response = await pay(client, inquiry)
            assert response.status_code == 200
            payment = response.json()
            assert payment["status"] == "Unknown"
            assert payment["reason"] == "biller timeout"
            assert datetime.fromisoformat(payment["next_query_at"]) == env.clock.now + timedelta(
                minutes=1
            )
            assert balance(env) == (Decimal("47.50"), Decimal("352.50"))
            # The mock stores success before the 12-second wait; the timeout is genuinely ambiguous.
            replay = await mock.post(
                "/v1/payments", json={"paylink_reference": payment["reference"]}
            )
            assert replay.json()["status"] == "SUCCESS"
            rejected = await client.post(
                f"/api/payments/{payment['reference']}/refund-requests",
                headers=auth("customer"),
                json={"reason": "timed out"},
            )
            assert rejected.status_code == 409
            env.clock.now += timedelta(minutes=1)
            await env.worker.run_once()
            assert env.biller.queries == [payment["reference"]]
            assert balance(env) == (Decimal("47.50"), Decimal("352.50"))


@pytest.mark.asyncio
async def test_retry_offsets_survive_worker_restart_and_exhaustion(payment_env, payment_client):
    env = payment_env
    env.biller.pay_status = UNKNOWN
    async with payment_client as client:
        inquiry = (await quote(client)).json()["reference"]
        reference = (await pay(client, inquiry)).json()["reference"]
        start = env.clock.now
        worker = PaymentWorker(env.service)
        for attempt, minutes in enumerate((1, 5, 15), start=1):
            due = start + timedelta(minutes=minutes)
            env.clock.now = due - timedelta(seconds=1)
            await worker.run_once()
            assert env.biller.queries == [reference] * (attempt - 1)
            env.clock.now = due
            await worker.run_once()
            assert env.biller.queries == [reference] * attempt
        env.clock.now += timedelta(hours=1)
        await worker.run_once()
        assert env.biller.queries == [reference] * 3
        response = await client.get(f"/api/payments/{reference}", headers=auth("customer"))
        assert response.json()["status"] == "Unknown"
        assert response.json()["query_attempts"] == 3
        assert response.json()["next_query_at"] is None
        assert balance(env) == (Decimal("47.50"), Decimal("352.50"))


@pytest.mark.asyncio
async def test_refusal_then_release_is_auditable_and_notifications_retry(
    payment_env,
    payment_client,
    monkeypatch,
):
    env = payment_env
    env.biller.amount = Decimal("240.00")
    env.ports.notifications_down = True

    transport = ASGITransport(app=aquaco_app(normal_delay=0))
    adapter = AquaCoAdapter("http://mock", transport=transport)
    async with (
        payment_client as client,
        AsyncClient(transport=transport, base_url="http://mock") as mock,
    ):

        async def aquaco_pay(_code, request):
            control = await mock.post(
                "/control/mode",
                json={
                    "mode": "refuse",
                    "value": "WATER_AMOUNT_EXCEEDED",
                },
            )
            assert control.is_success
            return await adapter.pay(request)

        monkeypatch.setattr(env.biller, "pay", aquaco_pay)
        inquiry = await quote(client, service="aquaco", fields={"number": "87654321"})
        payment = (await pay(client, inquiry.json()["reference"])).json()
        assert payment["status"] == "Refunded"
        assert payment["reason"] == "The payment amount exceeds the bill amount."
        reference = payment["reference"]
        path = f"/api/support/payments/{reference}"
        assert (await client.get(path, headers=auth("customer"))).status_code == 403
        assert (await client.get(path)).status_code == 401
        await env.worker.run_once()
        support = (await client.get(path, headers=auth("support"))).json()
        assert [entry["kind"] for entry in support["ledger_entries"]] == ["HOLD", "RELEASE"]
        assert [e["to_status"] for e in support["events"] if e["kind"] == "STATUS_CHANGE"] == [
            "Initiated",
            "FundsHeld",
            "SentToBiller",
            "Failed",
            "Refunded",
        ]
        assert any(e["kind"] == "BILLER_CALL" for e in support["events"])
        assert any(
            e["details"].get("error_code") == "WATER_AMOUNT_EXCEEDED" for e in support["events"]
        )
        assert support["notifications"][0]["status"] == "awaiting_handoff"
        env.ports.notifications_down = False
        env.clock.now += timedelta(seconds=env.service.rules.payment_notification_retry_seconds)
        await env.worker.run_once()
        support = (await client.get(path, headers=auth("support"))).json()
        assert [notice["kind"] for notice in support["notifications"]] == ["payment.failed"]
        actions = {entry["action"] for entry in support["audit"]}
        assert {
            "PAYMENT_FUNDS_HELD",
            "PAYMENT_SENT_TO_BILLER",
            "PAYMENT_FAILED",
            "PAYMENT_REFUNDED",
            "NOTIFICATION_QUEUED",
            "NOTIFICATION_HANDOFF_FAILED",
            "NOTIFICATION_HANDED_OFF",
        } <= actions
        assert (await events(client, reference)).json() == [
            {key: value for key, value in event.items() if key != "details"}
            for event in support["events"]
        ]
        assert (
            await client.get(f"/api/payments/{reference}", headers=auth("agent"))
        ).status_code == 404
        assert (await client.get("/api/payments?limit=1", headers=auth("customer"))).json() == [
            payment
        ]
    assert balance(env) == (Decimal("400.00"), Decimal("0.00"))


@pytest.mark.asyncio
async def test_refund_approval_is_atomic_and_keeps_original_completed(payment_env, payment_client):
    env = payment_env
    async with payment_client as client:
        inquiry = (await quote(client, "agent", "topupnet", amount="100")).json()
        assert inquiry["amount"] == "100.00"
        assert inquiry["total"] == "102.50"
        payment = (await pay(client, inquiry["reference"], role="agent")).json()
        assert payment["status"] == "Completed"
        reference = payment["reference"]
        assert balance(env, AGENT) == (Decimal("298.50"), Decimal("0.00"))
        request = await client.post(
            f"/api/payments/{reference}/refund-requests",
            headers=auth("agent"),
            json={"reason": "wrong number"},
        )
        assert request.is_success
        approval = f"/api/support/payments/{reference}/refund-approval"
        assert (await client.post(approval, headers=auth("agent"))).status_code == 403
        env.ports.fee_reverse_down = True
        with pytest.raises(RuntimeError, match="fee ledger unavailable"):
            await client.post(approval, headers=auth("support"))
        assert balance(env, AGENT) == (Decimal("298.50"), Decimal("0.00"))
        env.ports.fee_reverse_down = False
        replies = await asyncio.gather(
            *(client.post(approval, headers=auth("support")) for _ in range(2))
        )
        assert replies[0].json() == replies[1].json()
        assert replies[0].json()["refunded_amount"] == "102.50"
        support = (
            await client.get(f"/api/support/payments/{reference}", headers=auth("support"))
        ).json()
        assert support["payment"]["status"] == "Completed"
        kinds = [entry["kind"] for entry in support["ledger_entries"]]
        assert kinds == [
            "HOLD",
            "CAPTURE",
            "FEE",
            "COMMISSION",
            "REFUND",
            "FEE_REVERSAL",
            "COMMISSION_REVERSAL",
        ]
        actions = {entry["action"] for entry in support["audit"]}
        assert {"FEE_INCOME_RECORDED", "FEE_INCOME_REVERSED"} <= actions
        assert balance(env, AGENT) == (Decimal("400.00"), Decimal("0.00"))


@pytest.mark.asyncio
async def test_nfr5_every_payment_ledger_entry_has_an_audit_record(payment_env, payment_client):
    env = payment_env
    async with payment_client as client:
        inquiry = (await quote(client, "agent", "topupnet", amount="100")).json()
        payment = (await pay(client, inquiry["reference"], role="agent")).json()
        reference = payment["reference"]
        assert payment["status"] == "Completed"
        assert (
            await client.post(
                f"/api/payments/{reference}/refund-requests",
                headers=auth("agent"),
                json={"reason": "wrong number"},
            )
        ).is_success
        assert (
            await client.post(
                f"/api/support/payments/{reference}/refund-approval",
                headers=auth("support"),
            )
        ).is_success

        support = (
            await client.get(f"/api/support/payments/{reference}", headers=auth("support"))
        ).json()
        actions = {entry["action"] for entry in support["audit"]}
        for ledger_entry in support["ledger_entries"]:
            assert LEDGER_AUDIT[ledger_entry["kind"]] in actions
        assert {
            "PAYMENT_FUNDS_HELD",
            "PAYMENT_SENT_TO_BILLER",
            "PAYMENT_COMPLETED",
        } <= actions
        assert {"REFUND_REQUESTED", "REFUND_APPROVED"} <= actions
        assert all(
            entry["actor_role"] in {"agent", "support", "system"} for entry in support["audit"]
        )

        audit_path = f"/api/support/payments/{reference}/audit"
        assert (await client.get(audit_path, headers=auth("customer"))).status_code == 403
        assert (await client.get(audit_path, headers=auth("support"))).json() == support["audit"]
        assert (
            await client.get(f"/api/support/payments/{uuid4()}/audit", headers=auth("support"))
        ).status_code == 404
    assert balance(env, AGENT) == (Decimal("400.00"), Decimal("0.00"))


@pytest.mark.asyncio
async def test_callback_wins_concurrent_requery_without_duplicate_capture(
    payment_env, payment_client
):
    env = payment_env
    env.biller.pay_status = PENDING
    env.biller.query_status_value = FAILED
    async with payment_client as client:
        inquiry = (await quote(client, service="topupnet", amount="100.00")).json()
        payment = (await pay(client, inquiry["reference"])).json()
        assert payment["status"] == "SentToBiller"
        reference = payment["reference"]
        env.clock.now += timedelta(minutes=env.service.rules.billers.async_timeout_minutes)
        await env.worker.run_once()
        env.clock.now += timedelta(minutes=1)
        env.biller.allow_query.clear()
        job = RequeryPayment(UUID(reference))
        query = asyncio.create_task(job.execute(env.worker))
        try:
            await asyncio.wait_for(env.biller.query_entered.wait(), 2)
            await job.execute(PaymentWorker(env.service))
            callback = {
                "paylink_reference": reference,
                "biller_reference": "bill-1",
                "status": "SUCCESS",
            }
            endpoint = "/api/callbacks/topupnet"
            assert (await client.post(endpoint, json=callback)).status_code == 401
            signed = {"x-mock-token": "callback-test-only"}
            assert (
                await client.post("/api/callbacks/other", json=callback, headers=signed)
            ).status_code == 409
            callbacks = await asyncio.gather(
                *(client.post(endpoint, json=callback, headers=signed) for _ in range(2))
            )
            assert all(response.status_code == 200 for response in callbacks)
            assert sorted(response.json()["result"] for response in callbacks) == [
                "APPLIED",
                "DUPLICATE_IGNORED",
            ]
        finally:
            env.biller.allow_query.set()
            await query
        assert env.biller.queries == [reference]
        await env.worker.run_once()
        response = await client.get(f"/api/support/payments/{reference}", headers=auth("support"))
        support = response.json()
        assert support["payment"]["status"] == "Completed"
        assert [entry["kind"] for entry in support["ledger_entries"]] == ["HOLD", "CAPTURE", "FEE"]
        assert sorted(n["kind"] for n in support["notifications"]) == [
            "payment.completed",
            "payment.unknown",
        ]
        assert [e["source"] for e in support["events"] if e["kind"] == "BILLER_RESULT_IGNORED"] == [
            "requery",
        ]


@pytest.mark.asyncio
async def test_later_definitive_refusal_releases_unknown_once(payment_env, payment_client):
    env = payment_env
    env.biller.pay_status = UNKNOWN
    env.biller.query_status_value = FAILED
    async with payment_client as client:
        inquiry = (await quote(client)).json()["reference"]
        payment = (await pay(client, inquiry)).json()
        env.clock.now += timedelta(minutes=1)
        await env.worker.run_once()
        reference = payment["reference"]
        response = await client.get(f"/api/payments/{reference}", headers=auth("customer"))
        assert response.json()["status"] == "Refunded"
        assert response.json()["query_attempts"] == 1
    assert balance(env) == (Decimal("400.00"), Decimal("0.00"))


@pytest.mark.asyncio
async def test_expired_query_claim_is_recovered_and_settlement_can_complete(
    payment_env, payment_client
):
    env = payment_env
    env.biller.pay_status = UNKNOWN
    async with payment_client as client:
        inquiry = (await quote(client)).json()["reference"]
        reference = UUID((await pay(client, inquiry)).json()["reference"])
        env.clock.now += timedelta(minutes=1)
        original_token, biller_code = env.worker.claim_query(reference)
        # The first process stopped before it could record a result.
        rules = env.service.rules
        env.clock.now += timedelta(
            seconds=rules.billers.live_timeout_seconds + rules.payment_worker_poll_seconds,
        )
        new_worker = PaymentWorker(env.service)
        await new_worker.run_once()
        assert env.biller.queries == [str(reference)]
        stale = BillerResult(str(reference), FAILED, "bill-1")
        new_worker.finish_query(reference, original_token, stale)
        assert balance(env) == (Decimal("47.50"), Decimal("352.50"))
        success = BillerResult(str(reference), SUCCESS, "bill-1")
        payment = env.service.record_result(reference, biller_code, success, "reconciliation")
        assert payment.status == "Completed"
        assert payment.next_query_at is None
        assert payment.query_attempts == 1
        env.clock.now += timedelta(minutes=30)
        await new_worker.run_once()
        assert env.biller.queries == [str(reference)]
    assert balance(env) == (Decimal("47.50"), Decimal("0.00"))


@pytest.mark.asyncio
async def test_worker_recovers_committed_hold_and_expired_dispatch(payment_env, payment_client):
    env = payment_env
    async with payment_client as client:
        reference = UUID((await quote(client)).json()["reference"])
        inquiry = env.service._load_inquiry(CUSTOMER, reference)
        first, _ = env.service._reserve(CUSTOMER, inquiry, "held")
        assert first.status == "FundsHeld"
        await PaymentWorker(env.service).run_once()
        assert env.biller.calls[0].payment_ref == str(first.reference)
        assert (await pay(client, str(reference), "held")).json()["status"] == "Completed"

        agent_inquiry = UUID((await quote(client, "agent")).json()["reference"])
        second, _ = env.service._reserve(
            AGENT, env.service._load_inquiry(AGENT, agent_inquiry), "sent"
        )
        env.service._mark_sent(second.reference)
        env.clock.now += timedelta(seconds=env.service.rules.billers.live_timeout_seconds)
        await PaymentWorker(env.service).run_once()
        assert (await pay(client, str(agent_inquiry), "sent", "agent")).json()[
            "status"
        ] == "Unknown"
        assert len(env.biller.calls) == 1
        assert balance(env, AGENT) == (Decimal("47.50"), Decimal("352.50"))


@pytest.mark.asyncio
async def test_inquiry_amount_recheck_disabled_expired_and_fraud_rejection(
    payment_env, payment_client
):
    env = payment_env
    async with payment_client as client:
        assert (await quote(client, service="topupnet", amount=100.5)).status_code == 422
        env.biller.amount = None
        assert (await quote(client)).json() == {"detail": "meter not found"}
        env.biller.amount = Decimal("350.00")
        inquiry = (await quote(client)).json()["reference"]
        env.biller.amount = Decimal("360.00")
        assert (await pay(client, inquiry)).json() == {
            "detail": "bill amount changed; request a new quote"
        }
        env.ports.available = False
        assert (await pay(client, inquiry)).json() == {"detail": "biller unavailable"}
        env.ports.available = True
        env.biller.amount = Decimal("350.00")
        env.ports.reject = "daily limit exceeded"
        response = await pay(client, inquiry)
        assert response.json()["status"] == "Rejected"
        assert response.json()["reason"] == env.ports.reject
        env.clock.now += timedelta(minutes=env.service.rules.inquiry_validity_minutes)
        assert (await pay(client, inquiry, "new-key")).json() == {
            "detail": "inquiry expired; request a new quote"
        }
        assert (await pay(client, inquiry)).json() == response.json()
    assert balance(env) == (Decimal("400.00"), Decimal("0.00"))
    assert not env.biller.calls
    with env.sessions() as session:
        assert session.scalar(select(func.count()).select_from(NotificationOutbox)) == 0


@pytest.mark.asyncio
async def test_payment_routes_fail_closed_when_owner_ports_are_unbound():
    async with AsyncClient(
        transport=ASGITransport(app=create_app()), base_url="http://paylink.test"
    ) as client:
        assert (await quote(client)).status_code == 503


@pytest.mark.asyncio
async def test_admin_daily_totals_aggregate_completed_fees_commissions_and_failures(
    payment_env, payment_client
):
    env = payment_env
    async with payment_client as client:
        customer_inquiry = (await quote(client, service="topupnet", amount="100")).json()[
            "reference"
        ]
        customer_payment = (await pay(client, customer_inquiry, key="customer")).json()
        agent_inquiry = (await quote(client, "agent", service="topupnet", amount="100")).json()[
            "reference"
        ]
        agent_payment = (await pay(client, agent_inquiry, key="agent", role="agent")).json()
        env.biller.pay_status = FAILED
        failed_inquiry = (await quote(client, service="topupnet", amount="100")).json()["reference"]
        failed_payment = (await pay(client, failed_inquiry, key="failed")).json()
        assert customer_payment["status"] == "Completed"
        assert agent_payment["status"] == "Completed"
        assert failed_payment["status"] == "Refunded"

        totals = (await client.get("/api/admin/daily-totals", headers=auth("admin"))).json()
        assert totals == {
            "day": "2026-12-06",
            "timezone": "Africa/Cairo",
            "currency": "EGP",
            "payments_count": 2,
            "payments_value": "200.00",
            "fees_earned": "5.00",
            "commissions_paid": "1.00",
            "failures_by_biller": [{"biller_code": "TOPUPNET", "count": 1}],
        }

        empty = (
            await client.get(
                "/api/admin/daily-totals", params={"day": "2026-12-05"}, headers=auth("admin")
            )
        ).json()
        assert empty["payments_count"] == 0
        assert empty["payments_value"] == "0.00"
        assert empty["fees_earned"] == "0.00"
        assert empty["failures_by_biller"] == []

        denied = await client.get("/api/admin/daily-totals", headers=auth("support"))
        assert denied.status_code == 403
        missing = await client.get("/api/admin/daily-totals")
        assert missing.status_code == 401


@pytest.mark.asyncio
async def test_admin_daily_totals_net_refunds_and_use_cairo_business_days(
    payment_env, payment_client
):
    env = payment_env
    async with payment_client as client:
        inquiry = (await quote(client, service="topupnet", amount="100")).json()["reference"]
        payment = (await pay(client, inquiry, key="refund-me")).json()
        assert payment["status"] == "Completed"
        assert (
            await client.post(
                f"/api/payments/{payment['reference']}/refund-requests",
                headers=auth("customer"),
                json={"reason": "paid wrong bill"},
            )
        ).is_success
        assert (
            await client.post(
                f"/api/support/payments/{payment['reference']}/refund-approval",
                headers=auth("support"),
            )
        ).is_success
        totals = (await client.get("/api/admin/daily-totals", headers=auth("admin"))).json()
        assert totals["payments_count"] == 1
        assert totals["payments_value"] == "100.00"
        assert totals["fees_earned"] == "0.00"

        env.clock.now = datetime(2026, 12, 6, 21, 30, tzinfo=UTC)
        late_inquiry = (await quote(client, service="topupnet", amount="100")).json()["reference"]
        assert (await pay(client, late_inquiry, key="late")).json()["status"] == "Completed"
        late_totals = (
            await client.get(
                "/api/admin/daily-totals", params={"day": "2026-12-06"}, headers=auth("admin")
            )
        ).json()
        assert late_totals["payments_count"] == 2

        env.clock.now = datetime(2026, 12, 6, 22, 30, tzinfo=UTC)
        next_inquiry = (await quote(client, service="topupnet", amount="100")).json()["reference"]
        assert (await pay(client, next_inquiry, key="next")).json()["status"] == "Completed"
        next_day = (
            await client.get(
                "/api/admin/daily-totals", params={"day": "2026-12-07"}, headers=auth("admin")
            )
        ).json()
        assert next_day["payments_count"] == 1
        assert next_day["fees_earned"] == "2.50"


@pytest.mark.asyncio
async def test_inquiry_without_fee_rule_returns_meaningful_configuration_error(payment_env):
    env = payment_env
    repository = FeeConfigRepository()
    env.service.ports = replace(
        env.service.ports,
        fees=ConfiguredFeeService(repository, FeeConfigCache(repository)),
    )
    client = AsyncClient(
        transport=ASGITransport(app=create_app(env.service), raise_app_exceptions=False),
        base_url="http://paylink.test",
    )
    async with client:
        response = await quote(client)

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert "fee rule" in detail.lower()
    assert "electroco" in detail.lower()
    assert "admin" in detail.lower() or "configur" in detail.lower()


class UnsupportedCatalog:
    def __init__(self, customer_sets_amount: bool):
        self.customer_sets_amount = customer_sets_amount

    def payable(self, _session, service_id, fields):
        return PayableService(
            "gasco-prepaid",
            "GASCO",
            fields["number"],
            self.customer_sets_amount,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("customer_sets_amount", [False, True])
async def test_unsupported_biller_cannot_be_inquired_or_charged(
    payment_env,
    payment_client,
    customer_sets_amount,
):
    env = payment_env
    env.service.ports = replace(
        env.service.ports,
        catalog=UnsupportedCatalog(customer_sets_amount),
        billers=BillerGateway(load_config()),
    )
    payload = {
        "service_id": "gasco-prepaid",
        "fields": {"number": "12345678"},
    }
    if customer_sets_amount:
        payload["amount"] = "100.00"

    async with payment_client as client:
        response = await client.post(
            "/api/payments/inquiries",
            headers=auth("customer"),
            json=payload,
        )

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert "integration work is required" in detail.lower()
    assert "gasco" in detail.lower()
    assert balance(env) == (Decimal("400.00"), Decimal("0.00"))


@pytest.mark.asyncio
async def test_repeated_http_payment_request_replays_completed_aquaco_payment(
    payment_env,
    payment_client,
    monkeypatch,
):
    env = payment_env
    transport = ASGITransport(app=aquaco_app(normal_delay=0))
    pay_requests = use_aquaco_mock(env, monkeypatch, transport)

    async with payment_client as client:
        inquiry = await quote(
            client, service="aquaco", fields={"number": "87654321"}
        )
        assert inquiry.status_code == 201, inquiry.text
        assert inquiry.json()["amount"] == "240.00"

        first = await pay(
            client, inquiry.json()["reference"], key="same-http-key"
        )
        assert first.status_code == 200
        payment = first.json()
        assert payment["status"] == "Completed"

        replay = await pay(
            client, inquiry.json()["reference"], key="same-http-key"
        )
        assert replay.status_code == 200
        assert replay.json() == payment

        support = (
            await client.get(
                f"/api/support/payments/{payment['reference']}",
                headers=auth("support"),
            )
        ).json()
        assert [entry["kind"] for entry in support["ledger_entries"]] == [
            "HOLD",
            "CAPTURE",
            "FEE",
        ]

    assert len(pay_requests) == 1
    assert balance(env) == (Decimal("157.50"), Decimal("0.00"))


@pytest.mark.asyncio
async def test_new_payment_attempt_for_already_paid_aquaco_bill_is_rejected_and_released(
    payment_env,
    payment_client,
    monkeypatch,
):
    env = payment_env
    with env.sessions.begin() as session:
        env.ports.ledger(
            session, CUSTOMER.account_id, None, "TOPUP", Decimal("300.00")
        )
    transport = ASGITransport(app=aquaco_app(normal_delay=0))
    pay_requests = use_aquaco_mock(env, monkeypatch, transport)

    async with payment_client as client:
        first_inquiry = await quote(
            client, service="aquaco", fields={"number": "87654321"}
        )
        assert first_inquiry.status_code == 201, first_inquiry.text
        first = (
            await pay(
                client,
                first_inquiry.json()["reference"],
                key="first-aquaco-key",
            )
        ).json()
        assert first["status"] == "Completed"
        assert balance(env) == (Decimal("457.50"), Decimal("0.00"))

        second_inquiry = await quote(
            client, service="aquaco", fields={"number": "87654321"}
        )
        assert second_inquiry.status_code == 201, second_inquiry.text
        second = (
            await pay(
                client,
                second_inquiry.json()["reference"],
                key="second-aquaco-key",
            )
        ).json()
        assert second["reference"] != first["reference"]
        assert second["status"] == "Refunded"
        assert second["reason"] == "This water bill has already been paid."

        original = await client.get(
            f"/api/payments/{first['reference']}", headers=auth("customer")
        )
        assert original.json()["status"] == "Completed"

        first_support = (
            await client.get(
                f"/api/support/payments/{first['reference']}",
                headers=auth("support"),
            )
        ).json()
        second_support = (
            await client.get(
                f"/api/support/payments/{second['reference']}",
                headers=auth("support"),
            )
        ).json()
        assert [entry["kind"] for entry in first_support["ledger_entries"]] == [
            "HOLD",
            "CAPTURE",
            "FEE",
        ]
        assert [entry["kind"] for entry in second_support["ledger_entries"]] == [
            "HOLD",
            "RELEASE",
        ]
        assert [
            event["to_status"]
            for event in second_support["events"]
            if event["kind"] == "STATUS_CHANGE"
        ] == ["Initiated", "FundsHeld", "SentToBiller", "Failed", "Refunded"]
        assert balance(env) == (Decimal("457.50"), Decimal("0.00"))

        refund = await client.post(
            f"/api/payments/{second['reference']}/refund-requests",
            headers=auth("customer"),
            json={"reason": "duplicate bill"},
        )
        assert refund.status_code == 409
        assert balance(env) == (Decimal("457.50"), Decimal("0.00"))

    assert len(pay_requests) == 2
    with env.sessions() as session:
        assert session.scalar(select(func.count()).select_from(RefundRequest)) == 0
        second_entries = (
            session.execute(
                text(
                    "SELECT kind FROM test_ledger WHERE reference=:reference ORDER BY id"
                ),
                {"reference": UUID(second["reference"])},
            )
            .scalars()
            .all()
        )
        assert second_entries == ["HOLD", "RELEASE"]
