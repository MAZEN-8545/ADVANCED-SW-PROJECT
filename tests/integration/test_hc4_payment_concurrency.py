"""HC-4 / US-34 PostgreSQL acceptance test: concurrent payments from one wallet.

Two simultaneous API payment confirmations use distinct idempotency keys but each
requires the wallet's full available balance. The real PaymentService and HTTP API,
the real WalletAdapter and PostgreSQL rows are used; customer creation and funding go
through the public accounts/wallet API. Only teammate-owned non-wallet ports are
small test doubles. Exactly one payment completes, the other is Rejected for
insufficient funds, no hold or ledger movement is duplicated, and no balance goes
negative.
"""

import asyncio
import os
import secrets
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.accounts_wallet import models as wallet_models  # noqa: F401
from app.accounts_wallet.adapter import WalletAdapter
from app.accounts_wallet.fee_ledger import FeeLedgerAdapter
from app.accounts_wallet.models import (
    PLATFORM_ACCOUNT_ID,
    FundsHold,
    HoldStatus,
    LedgerEntry,
    LedgerEntryType,
    Platform,
    Wallet,
)
from app.accounts_wallet.service import WalletService
from app.biller_integration.base import BillerResult, BillerStatus
from app.fees_commissions import models as fee_models  # noqa: F401
from app.fees_commissions.cache import FeeConfigCache
from app.fees_commissions.repository import FeeConfigRepository
from app.fees_commissions.service import ConfiguredFeeService
from app.fraud_checks import models as fraud_models  # noqa: F401
from app.fraud_checks.cache import FraudConfigCache
from app.fraud_checks.configured import ConfiguredFraudService
from app.fraud_checks.models import FraudAttempt
from app.fraud_checks.repository import FraudConfigRepository
from app.main import create_app
from app.payment_processing import models as payment_models  # noqa: F401
from app.payment_processing.config import PaymentRules
from app.payment_processing.contracts import PayableService, PaymentFee, PaymentPorts
from app.payment_processing.models import Payment
from app.payment_processing.service import PaymentService
from app.shared import audit as audit_models  # noqa: F401
from app.shared.auth import TokenAuth
from app.shared.db import Base, get_session


class FakeCatalog:
    __test__ = False

    def payable(self, _session, service_id, fields):
        if service_id != "electroco-prepaid" or "meter_number" not in fields:
            raise AssertionError("HC-4 test only uses the configured inquiry")
        return PayableService(
            service_id=service_id,
            biller_code="ELECTROCO",
            customer_identifier=fields["meter_number"],
            customer_sets_amount=False,
        )


class ElectricityCatalog:
    """Paid-service key matching the default electricity fee rule in business_rules.yaml."""

    __test__ = False

    def payable(self, _session, service_id, fields):
        if service_id != "electricity" or "meter_number" not in fields:
            raise AssertionError("HC-4 real-adapter test only uses electricity")
        return PayableService(
            service_id=service_id,
            biller_code="ELECTROCO",
            customer_identifier=fields["meter_number"],
            customer_sets_amount=False,
        )


class NoFraud:
    def rejection_reason(self, _session, _payer, _reference, _amount):
        return None


class FixedFees:
    def quote(self, _session, _service, _amount, _payer):
        return PaymentFee(Decimal("2.50"), Decimal("0.00"))

    def settle(self, _session, _payer, _reference, _fee):
        return None

    def reverse(self, _session, _payer, _reference, _fee, _approved_by):
        return None


class NoNotifications:
    def enqueue(self, _session, _notice):
        return None

    def history(self, _session, _reference):
        return []


class BarrierBiller:
    __test__ = False

    def __init__(self):
        self.inquiry_barrier = None
        self.inquiry_waits = 0
        self.pay_calls = []

    async def inquire(self, _service):
        if self.inquiry_barrier is not None:
            self.inquiry_waits += 1
            await asyncio.wait_for(self.inquiry_barrier.wait(), timeout=10)
        return Decimal("350.00")

    async def pay(self, biller_code, request):
        self.pay_calls.append((biller_code, request.payment_ref))
        return BillerResult(request.payment_ref, BillerStatus.SUCCESS, "HC4-BILLER-1")

    async def query_status(self, _biller_code, reference):
        return BillerResult(reference, BillerStatus.UNKNOWN)

    async def verify_callback(self, _biller_code, _headers, _body):
        return False


@pytest.fixture
def hc4_postgres_env():
    database_url = os.getenv("PAYLINK_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip(
            "Set PAYLINK_TEST_DATABASE_URL to a disposable PostgreSQL database "
            "to run the HC-4 payment acceptance test"
        )

    schema = f"hc4_payment_{uuid4().hex}"
    admin = create_engine(database_url)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(
        database_url,
        connect_args={"options": f"-csearch_path={schema}"},
    )
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    application = None
    try:
        Base.metadata.create_all(engine)
        auth = TokenAuth(secrets.token_urlsafe(48), ttl_seconds=300)
        biller = BarrierBiller()
        ports = PaymentPorts(
            auth=auth,
            catalog=FakeCatalog(),
            wallet=WalletAdapter(),
            fraud=NoFraud(),
            fees=FixedFees(),
            billers=biller,
            notifications=NoNotifications(),
        )
        service = PaymentService(sessions, ports, PaymentRules.load())
        application = create_app(payment_service=service, auth=auth)

        def override():
            with sessions() as session:
                yield session

        application.dependency_overrides[get_session] = override
        yield SimpleNamespace(
            application=application,
            sessions=sessions,
            auth=auth,
            biller=biller,
        )
    finally:
        if application is not None:
            application.dependency_overrides.clear()
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.fixture
def hc4_real_adapters_postgres_env():
    database_url = os.getenv("PAYLINK_TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not database_url:
        pytest.skip(
            "Set PAYLINK_TEST_DATABASE_URL to a disposable PostgreSQL database "
            "to run the HC-4 real-adapter acceptance test"
        )

    schema = f"hc4_real_adapters_{uuid4().hex}"
    admin = create_engine(database_url)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(
        database_url,
        connect_args={"options": f"-csearch_path={schema}"},
    )
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    application = None
    try:
        Base.metadata.create_all(engine)
        with sessions.begin() as session:
            platform = Platform(id=PLATFORM_ACCOUNT_ID, display_name="PayLink Platform")
            session.add(platform)
            session.flush()
            session.add(Wallet(account_id=platform.id, currency="EGP"))

        auth = TokenAuth(secrets.token_urlsafe(48), ttl_seconds=300)
        biller = BarrierBiller()
        fraud_repository = FraudConfigRepository()
        fee_repository = FeeConfigRepository()
        ports = PaymentPorts(
            auth=auth,
            catalog=ElectricityCatalog(),
            wallet=WalletAdapter(),
            fraud=ConfiguredFraudService(fraud_repository, FraudConfigCache(fraud_repository)),
            fees=ConfiguredFeeService(
                fee_repository,
                FeeConfigCache(fee_repository),
                ledger=FeeLedgerAdapter(),
            ),
            billers=biller,
            notifications=NoNotifications(),
        )
        service = PaymentService(sessions, ports, PaymentRules.load())
        application = create_app(payment_service=service, auth=auth)

        def override():
            with sessions() as session:
                yield session

        application.dependency_overrides[get_session] = override
        yield SimpleNamespace(
            application=application,
            sessions=sessions,
            auth=auth,
            biller=biller,
        )
    finally:
        if application is not None:
            application.dependency_overrides.clear()
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def _client(env):
    return AsyncClient(
        transport=ASGITransport(app=env.application),
        base_url="http://paylink.test",
    )


def _auth_headers(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_hc4_two_simultaneous_payments_from_one_wallet_never_overdraw(hc4_postgres_env):
    env = hc4_postgres_env
    async with _client(env) as client:
        registered = await client.post(
            "/accounts/customers",
            json={
                "phone_number": "01000000777",
                "password": "CorrectHorse1!",
                "display_name": "HC4 Customer",
            },
        )
        assert registered.status_code == 201, registered.text
        customer_id = UUID(registered.json()["id"])
        headers = _auth_headers(env.auth.issue(customer_id, "customer"))

        funded = await client.post(
            "/wallet/top-ups/card",
            headers={**headers, "Idempotency-Key": "hc4-funding"},
            json={"amount": "352.50", "card_token": "ok-hc4"},
        )
        assert funded.status_code == 201, funded.text

        before = await client.get("/wallet/balance", headers=headers)
        assert before.status_code == 200
        assert before.json()["available"] == "352.50"
        assert before.json()["held"] == "0.00"

        quoted = await client.post(
            "/api/payments/inquiries",
            headers=headers,
            json={
                "service_id": "electroco-prepaid",
                "fields": {"meter_number": "12345678"},
            },
        )
        assert quoted.status_code == 201, quoted.text
        inquiry = quoted.json()
        assert inquiry["amount"] == "350.00"
        assert inquiry["fee"] == "2.50"
        assert inquiry["total"] == "352.50"
        assert Decimal(inquiry["total"]) == Decimal(before.json()["available"])

        env.biller.inquiry_barrier = asyncio.Barrier(2)
        payment_body = {"inquiry_reference": inquiry["reference"]}
        responses = await asyncio.gather(
            client.post(
                "/api/payments",
                headers={**headers, "Idempotency-Key": "hc4-payment-a"},
                json=payment_body,
            ),
            client.post(
                "/api/payments",
                headers={**headers, "Idempotency-Key": "hc4-payment-b"},
                json=payment_body,
            ),
        )

    assert env.biller.inquiry_waits == 2
    assert all(response.status_code == 200 for response in responses), [
        response.text for response in responses
    ]
    by_key = {
        "hc4-payment-a": responses[0].json(),
        "hc4-payment-b": responses[1].json(),
    }
    assert sorted(payment["status"] for payment in by_key.values()) == [
        "Completed",
        "Rejected",
    ]
    winner = next(payment for payment in by_key.values() if payment["status"] == "Completed")
    loser = next(payment for payment in by_key.values() if payment["status"] == "Rejected")
    assert loser["reason"] == "insufficient funds"
    assert winner["reference"] != loser["reference"]
    assert len(env.biller.pay_calls) == 1
    assert env.biller.pay_calls[0][1] == winner["reference"]

    with env.sessions() as session:
        wallet = session.scalar(select(Wallet).where(Wallet.account_id == customer_id))
        assert wallet is not None
        payments = list(session.scalars(select(Payment).where(Payment.payer_id == customer_id)))
        assert len(payments) == 2
        assert {payment.idempotency_key for payment in payments} == {
            "hc4-payment-a",
            "hc4-payment-b",
        }
        assert {payment.status.value for payment in payments} == {"Completed", "Rejected"}
        rejected_payment = next(
            payment for payment in payments if payment.status.value == "Rejected"
        )
        assert str(rejected_payment.reference) == loser["reference"]

        holds = list(session.scalars(select(FundsHold).where(FundsHold.wallet_id == wallet.id)))
        assert len(holds) == 1
        assert str(holds[0].payment_reference) == winner["reference"]
        assert holds[0].amount == Decimal("352.50")
        assert holds[0].status is HoldStatus.CAPTURED

        ledger = list(
            session.scalars(
                select(LedgerEntry)
                .where(LedgerEntry.wallet_id == wallet.id)
                .order_by(LedgerEntry.created_at, LedgerEntry.id)
            )
        )
        references = [entry.reference for entry in ledger]
        assert loser["reference"] not in references
        assert references.count(winner["reference"]) == 2
        assert [entry.type for entry in ledger if entry.reference == winner["reference"]] == [
            LedgerEntryType.PAYMENT_HOLD,
            LedgerEntryType.PAYMENT_CAPTURE,
        ]
        assert (
            session.scalar(
                select(func.count())
                .select_from(LedgerEntry)
                .where(
                    LedgerEntry.wallet_id == wallet.id,
                    LedgerEntry.type == LedgerEntryType.PAYMENT_HOLD,
                )
            )
            == 1
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(LedgerEntry)
                .where(
                    LedgerEntry.wallet_id == wallet.id,
                    LedgerEntry.type == LedgerEntryType.HOLD_RELEASE,
                )
            )
            == 0
        )

        running_available = Decimal("0.00")
        running_held = Decimal("0.00")
        for entry in ledger:
            running_available += entry.available_delta
            running_held += entry.held_delta
            assert running_available >= 0
            assert running_held >= 0
        assert running_available == Decimal("0.00")
        assert running_held == Decimal("0.00")
        balances = WalletService(session).balances(wallet.id)
        assert balances.available == Decimal("0.00")
        assert balances.held == Decimal("0.00")

    # The losing transaction committed as Rejected (not left aborted) and the
    # database session remains usable for the follow-up refill and payment.
    async with _client(env) as client:
        refreshed = await client.post(
            "/wallet/top-ups/card",
            headers={**headers, "Idempotency-Key": "hc4-refill"},
            json={"amount": "352.50", "card_token": "ok-hc4"},
        )
        assert refreshed.status_code == 201, refreshed.text
        env.biller.inquiry_barrier = None
        follow_up = await client.post(
            "/api/payments",
            headers={**headers, "Idempotency-Key": "hc4-payment-c"},
            json=payment_body,
        )
        assert follow_up.status_code == 200, follow_up.text
        assert follow_up.json()["status"] == "Completed"
        assert follow_up.json()["reference"] != winner["reference"]

    with env.sessions() as session:
        wallet = session.scalar(select(Wallet).where(Wallet.account_id == customer_id))
        assert wallet is not None
        ledger = list(
            session.scalars(
                select(LedgerEntry)
                .where(LedgerEntry.wallet_id == wallet.id)
                .order_by(LedgerEntry.created_at, LedgerEntry.id)
            )
        )
        running_available = Decimal("0.00")
        running_held = Decimal("0.00")
        for entry in ledger:
            running_available += entry.available_delta
            running_held += entry.held_delta
            assert running_available >= 0
            assert running_held >= 0
        assert running_available == Decimal("0.00")
        assert running_held == Decimal("0.00")
        assert (
            session.scalar(
                select(func.count()).select_from(FundsHold).where(FundsHold.wallet_id == wallet.id)
            )
            == 2
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(LedgerEntry)
                .where(
                    LedgerEntry.wallet_id == wallet.id,
                    LedgerEntry.type == LedgerEntryType.PAYMENT_HOLD,
                )
            )
            == 2
        )
        assert rejected_payment.reference == UUID(loser["reference"])
        assert rejected_payment.created_at is not None


@pytest.mark.asyncio
async def test_hc4_real_fraud_and_fees_adapters_never_overdraw(hc4_real_adapters_postgres_env):
    """Same concurrent-payment race through the configured Fraud and Fees adapters.

    Fraud Checks reads limits and writes FraudAttempt rows under the same payer lock;
    Fees reads the configured tariff and settles fee income to the platform wallet.
    """
    env = hc4_real_adapters_postgres_env
    async with _client(env) as client:
        registered = await client.post(
            "/accounts/customers",
            json={
                "phone_number": "01000000778",
                "password": "CorrectHorse1!",
                "display_name": "HC4 Real Adapters",
            },
        )
        assert registered.status_code == 201, registered.text
        customer_id = UUID(registered.json()["id"])
        headers = _auth_headers(env.auth.issue(customer_id, "customer"))

        funded = await client.post(
            "/wallet/top-ups/card",
            headers={**headers, "Idempotency-Key": "hc4-real-funding"},
            json={"amount": "352.50", "card_token": "ok-hc4-real"},
        )
        assert funded.status_code == 201, funded.text

        quoted = await client.post(
            "/api/payments/inquiries",
            headers=headers,
            json={
                "service_id": "electricity",
                "fields": {"meter_number": "12345678"},
            },
        )
        assert quoted.status_code == 201, quoted.text
        inquiry = quoted.json()
        assert inquiry["amount"] == "350.00"
        assert inquiry["fee"] == "2.50"
        assert inquiry["total"] == "352.50"

        env.biller.inquiry_barrier = asyncio.Barrier(2)
        payment_body = {"inquiry_reference": inquiry["reference"]}
        responses = await asyncio.gather(
            client.post(
                "/api/payments",
                headers={**headers, "Idempotency-Key": "hc4-real-payment-a"},
                json=payment_body,
            ),
            client.post(
                "/api/payments",
                headers={**headers, "Idempotency-Key": "hc4-real-payment-b"},
                json=payment_body,
            ),
        )

    assert all(response.status_code == 200 for response in responses), [
        response.text for response in responses
    ]
    statuses = sorted(response.json()["status"] for response in responses)
    assert statuses == ["Completed", "Rejected"]
    winner_body = next(
        response.json() for response in responses if response.json()["status"] == "Completed"
    )
    loser_body = next(
        response.json() for response in responses if response.json()["status"] == "Rejected"
    )
    winner, loser = winner_body, loser_body
    assert loser["reason"] == "insufficient funds"
    assert env.biller.inquiry_waits == 2
    assert len(env.biller.pay_calls) == 1
    assert env.biller.pay_calls[0][1] == winner["reference"]

    with env.sessions() as session:
        wallet = session.scalar(select(Wallet).where(Wallet.account_id == customer_id))
        assert wallet is not None
        payments = list(session.scalars(select(Payment).where(Payment.payer_id == customer_id)))
        assert len(payments) == 2
        assert {payment.idempotency_key for payment in payments} == {
            "hc4-real-payment-a",
            "hc4-real-payment-b",
        }

        attempts = list(session.scalars(select(FraudAttempt)))
        assert len(attempts) == 2
        assert {str(attempt.reference) for attempt in attempts} == {
            winner["reference"],
            loser["reference"],
        }
        assert all(attempt.payer_id == customer_id for attempt in attempts)
        assert all(attempt.amount == Decimal("350.00") for attempt in attempts)
        assert all(attempt.rejection_reason is None for attempt in attempts)

        holds = list(session.scalars(select(FundsHold).where(FundsHold.wallet_id == wallet.id)))
        assert len(holds) == 1
        assert str(holds[0].payment_reference) == winner["reference"]
        assert holds[0].amount == Decimal("352.50")
        assert holds[0].status is HoldStatus.CAPTURED

        ledger = list(
            session.scalars(
                select(LedgerEntry)
                .where(LedgerEntry.wallet_id == wallet.id)
                .order_by(LedgerEntry.created_at, LedgerEntry.id)
            )
        )
        assert loser["reference"] not in [entry.reference for entry in ledger]
        assert [entry.reference for entry in ledger].count(winner["reference"]) == 2
        running_available = Decimal("0.00")
        running_held = Decimal("0.00")
        for entry in ledger:
            running_available += entry.available_delta
            running_held += entry.held_delta
            assert running_available >= 0
            assert running_held >= 0
        assert running_available == Decimal("0.00")
        assert running_held == Decimal("0.00")
        balances = WalletService(session).balances(wallet.id)
        assert balances.available == Decimal("0.00")
        assert balances.held == Decimal("0.00")

        platform_wallet = session.scalar(
            select(Wallet).where(Wallet.account_id == PLATFORM_ACCOUNT_ID)
        )
        assert platform_wallet is not None
        platform_balances = WalletService(session).balances(platform_wallet.id)
        assert platform_balances.available == Decimal("2.50")
        assert platform_balances.held == Decimal("0.00")
