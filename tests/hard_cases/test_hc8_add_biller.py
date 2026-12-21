"""HC-8: adding a new biller touches only adapter, registration, configuration and tests.

A throwaway fourth biller (``DEMOCO``) is registered in the in-memory ``_REGISTRY``
and described by one extra YAML block copied from the real ``config/billers.yaml``.
No gateway, composition, payment or HTTP module knows the biller exists; the full
``PaymentService`` inquiry and payment path reaches it through the real
``BillerGateway`` and composition adapters.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.accounts_wallet import models as wallet_models  # noqa: F401
from app.accounts_wallet.adapter import WalletAdapter
from app.accounts_wallet.fee_ledger import FeeLedgerAdapter
from app.accounts_wallet.models import PLATFORM_ACCOUNT_ID, Platform, Wallet
from app.accounts_wallet.service import WalletService, register_customer
from app.biller_catalog import models as catalog_models  # noqa: F401
from app.biller_catalog.adapter import CatalogAdapter
from app.biller_catalog.models import BillerCategory, IntegrationStyle
from app.biller_catalog.service import CatalogService
from app.biller_integration import factory
from app.biller_integration.base import (
    BillerAdapter,
    BillerRequest,
    BillerResult,
    BillerStatus,
)
from app.biller_integration.config import load_config
from app.biller_integration.factory import get_adapter
from app.biller_integration.gateway import BillerGateway
from app.fees_commissions import models as fee_models  # noqa: F401
from app.fees_commissions.cache import FeeConfigCache
from app.fees_commissions.config import FeesRules, FixedRule
from app.fees_commissions.repository import FeeConfigRepository
from app.fees_commissions.service import ConfiguredFeeService
from app.fraud_checks import models as fraud_models  # noqa: F401
from app.fraud_checks.cache import FraudConfigCache
from app.fraud_checks.configured import ConfiguredFraudService
from app.fraud_checks.repository import FraudConfigRepository
from app.payment_processing import models as payment_models  # noqa: F401
from app.payment_processing.composition import NullNotificationAdapter
from app.payment_processing.config import PaymentRules
from app.payment_processing.contracts import PayableService, PaymentPorts, Principal
from app.payment_processing.models import Payment
from app.payment_processing.service import PaymentService
from app.payment_processing.state import PaymentStatus
from app.shared import audit as audit_models  # noqa: F401
from app.shared.auth import TokenAuth
from app.shared.db import Base

ROOT = Path(__file__).resolve().parents[2]
APP_ROOT = ROOT / "app"
BILLERS_YAML = ROOT / "config" / "billers.yaml"


class DemoCoAdapter(BillerAdapter):
    """Throwaway adapter standing in for a new adapter file."""

    instances: list[DemoCoAdapter] = []

    def __init__(
        self,
        base_url: str,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
        callback_url: str | None = None,
    ) -> None:
        super().__init__(timeout_s, callback_url)
        self.base_url = base_url
        self.transport = transport
        self.inquiries: list[str] = []
        self.payments: list[BillerRequest] = []
        DemoCoAdapter.instances.append(self)

    async def _inquire(self, service: PayableService) -> Decimal:
        self.inquiries.append(service.customer_identifier)
        return Decimal("100.00")

    async def _pay(self, request: BillerRequest) -> BillerResult:
        self.payments.append(request)
        return BillerResult(
            request.payment_ref,
            BillerStatus.SUCCESS,
            "DEMO-REF-1",
            reason="democo confirmed",
        )


def _config_with_new_biller(tmp_path: Path) -> tuple[Path, dict]:
    """Append one YAML block to a copy of the real biller config (config-only change)."""
    text = BILLERS_YAML.read_text(encoding="utf-8")
    addition = (
        "\n  DEMOCO:\n"
        '    base_url: "http://democo.test"\n'
        "    timeout_s: 4.0\n"
        '    callback_secret: "democo-callback-secret"\n'
    )
    path = tmp_path / "billers.yaml"
    path.write_text(text + addition, encoding="utf-8")
    return path, load_config(path)


def _postgres_sessions():
    database_url = os.getenv("PAYLINK_TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if not database_url:
        pytest.skip(
            "Set PAYLINK_TEST_DATABASE_URL to a disposable PostgreSQL database "
            "to run the HC-8 payment-path test"
        )
    schema = f"hc8_add_biller_{uuid4().hex}"
    admin = create_engine(database_url)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(
        database_url,
        connect_args={"options": f"-csearch_path={schema}"},
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    return admin, engine, sessions, schema


def test_hc8_factory_and_gateway_build_new_biller_from_registry_and_yaml_only(
    monkeypatch, tmp_path
):
    DemoCoAdapter.instances.clear()
    path, config = _config_with_new_biller(tmp_path)
    assert path.exists()
    monkeypatch.setitem(factory._REGISTRY, "DEMOCO", DemoCoAdapter)

    adapter = get_adapter("DEMOCO", config)

    assert isinstance(adapter, DemoCoAdapter)
    assert adapter.base_url == "http://democo.test"
    assert adapter.timeout_s == 4.0
    assert adapter.callback_url == "http://paylink:8000/api/callbacks/democo"
    assert len(DemoCoAdapter.instances) == 1

    # No production module outside registration/config knows the new biller or branches
    # on a concrete adapter. The gateway and composition root stay untouched.
    for source in APP_ROOT.rglob("*.py"):
        text = source.read_text(encoding="utf-8")
        assert "DEMOCO" not in text, source
        assert "DemoCoAdapter" not in text, source
    for name in ("gateway.py", "factory.py"):
        source = (APP_ROOT / "biller_integration" / name).read_text(encoding="utf-8")
        assert "is TopUpNetAdapter" not in source
    composition = (APP_ROOT / "payment_processing" / "composition.py").read_text(encoding="utf-8")
    for concrete in ("ElectroCoAdapter", "AquaCoAdapter", "TopUpNetAdapter", "DEMOCO"):
        assert concrete not in composition


@pytest.mark.asyncio
async def test_hc8_gateway_exposes_all_biller_port_operations_for_new_biller(monkeypatch, tmp_path):
    _, config = _config_with_new_biller(tmp_path)
    monkeypatch.setitem(factory._REGISTRY, "DEMOCO", DemoCoAdapter)
    gateway = BillerGateway(config)

    assert await gateway.inquire(PayableService("democo-prepaid", "DEMOCO", "METER-1")) == Decimal(
        "100.00"
    )
    status = await gateway.query_status("DEMOCO", "PAY-1")
    assert status.status is BillerStatus.SUCCESS
    assert status.biller_ref == "DEMO-REF-1"

    body = b'{"paylink_reference":"x","status":"SUCCESS"}'
    signature = hmac.new(b"democo-callback-secret", body, hashlib.sha256).hexdigest()
    assert await gateway.verify_callback("DEMOCO", {"X-Callback-Signature": signature}, body)
    assert not await gateway.verify_callback("DEMOCO", {"X-Callback-Signature": "bad"}, body)


@pytest.mark.asyncio
async def test_hc8_extra_service_under_supported_biller_reuses_adapter_without_new_code(
    monkeypatch, tmp_path
):
    """Services are catalog data keyed by public_id, not adapter registry entries.

    Adding another service under an already-supported biller needs no new adapter,
    ``_REGISTRY`` entry, YAML block or gateway branch: both services resolve through
    the same biller-code adapter.
    """
    DemoCoAdapter.instances.clear()
    _, config = _config_with_new_biller(tmp_path)
    registry_before = set(factory._REGISTRY)
    monkeypatch.setitem(factory._REGISTRY, "DEMOCO", DemoCoAdapter)
    gateway = BillerGateway(config)

    first = await gateway.inquire(PayableService("democo-prepaid", "DEMOCO", "METER-1"))
    second = await gateway.inquire(PayableService("democo-postpaid", "DEMOCO", "ACCT-2"))

    assert first == second == Decimal("100.00")
    assert len(DemoCoAdapter.instances) == 1
    assert DemoCoAdapter.instances[0].inquiries == ["METER-1", "ACCT-2"]
    assert set(factory._REGISTRY) - {"DEMOCO"} == registry_before
    assert "democo-prepaid" not in factory._REGISTRY
    assert "democo-postpaid" not in factory._REGISTRY


@pytest.mark.asyncio
async def test_hc8_new_biller_requires_fee_rule_and_reaches_payment_path(monkeypatch, tmp_path):
    DemoCoAdapter.instances.clear()
    monkeypatch.setitem(factory._REGISTRY, "DEMOCO", DemoCoAdapter)
    _, config = _config_with_new_biller(tmp_path)
    admin, engine, sessions, schema = _postgres_sessions()
    try:
        with sessions.begin() as session:
            platform = Platform(id=PLATFORM_ACCOUNT_ID, display_name="PayLink Platform")
            session.add(platform)
            session.flush()
            session.add(Wallet(account_id=platform.id, currency="EGP"))
            customer, _wallet = register_customer(
                session,
                phone_number="01000003001",
                display_name="HC8 Customer",
                password="CorrectHorse1!",
            )
            catalog = CatalogService(session)
            biller = catalog.create_biller(
                code="DEMOCO",
                name="DemoCo",
                category=BillerCategory.ELECTRICITY,
                integration_style=IntegrationStyle.REST_SYNC,
            )
            service = catalog.create_service(
                biller.id,
                public_id="democo-prepaid",
                name="DemoCo Prepaid",
                identifier_field="meter_number",
                min_amount=Decimal("5.00"),
                max_amount=Decimal("10000.00"),
            )
            catalog.add_input_field(
                service.id,
                name="meter_number",
                label="Meter number",
                display_order=1,
            )
            # A second service under the same supported biller is catalog data only:
            # no new adapter, registry entry, YAML block or gateway branch is added.
            second_service = catalog.create_service(
                biller.id,
                public_id="democo-postpaid",
                name="DemoCo Postpaid",
                identifier_field="account_number",
                min_amount=Decimal("5.00"),
                max_amount=Decimal("10000.00"),
            )
            catalog.add_input_field(
                second_service.id,
                name="account_number",
                label="Account number",
                display_order=1,
            )
            WalletService(session).top_up_by_card(
                customer.id,
                amount=Decimal("500.00"),
                card_token="ok-hc8",
                idempotency_key="hc8-funding",
            )
            customer_id = customer.id

        payer = Principal(customer_id, "customer")
        auth = TokenAuth("hc8-test-secret-that-is-at-least-32-characters")
        default_fee_repository = FeeConfigRepository()
        missing_rule_fees = ConfiguredFeeService(
            default_fee_repository,
            FeeConfigCache(default_fee_repository),
            ledger=FeeLedgerAdapter(),
        )
        payable = PayableService("democo-prepaid", "DEMOCO", "METER-1")
        with sessions() as session:
            with pytest.raises(ValueError, match="no fee rule"):
                missing_rule_fees.quote(session, payable, Decimal("100.00"), payer)

        defaults = FeesRules.load()
        configured = FeesRules(
            fees={
                **defaults.fees,
                "DEMOCO": FixedRule(type="fixed", amount=Decimal("3.00")),
            },
            promotion=defaults.promotion,
            commission=defaults.commission,
        )
        fee_repository = FeeConfigRepository(defaults=configured)
        fraud_repository = FraudConfigRepository()
        ports = PaymentPorts(
            auth=auth,
            catalog=CatalogAdapter(),
            wallet=WalletAdapter(),
            fraud=ConfiguredFraudService(fraud_repository, FraudConfigCache(fraud_repository)),
            fees=ConfiguredFeeService(
                fee_repository,
                FeeConfigCache(fee_repository),
                ledger=FeeLedgerAdapter(),
            ),
            billers=BillerGateway(config),
            notifications=NullNotificationAdapter(),
        )
        service = PaymentService(sessions, ports, PaymentRules.load())

        quote = await service.inquire(
            payer,
            "democo-prepaid",
            {"meter_number": "METER-1"},
            None,
        )
        assert quote.amount == Decimal("100.00")
        assert quote.fee == Decimal("3.00")

        payment = await service.confirm(payer, quote.reference, "hc8-payment-key")

        assert payment.status is PaymentStatus.COMPLETED
        assert payment.biller_code == "DEMOCO"
        assert payment.biller_reference == "DEMO-REF-1"
        assert payment.amount == Decimal("100.00")
        assert payment.fee == Decimal("3.00")
        assert len(DemoCoAdapter.instances) == 1
        adapter = DemoCoAdapter.instances[0]
        assert adapter.base_url == "http://democo.test"
        assert adapter.timeout_s == 4.0

        second_quote = await service.inquire(
            payer,
            "democo-postpaid",
            {"account_number": "ACCT-2"},
            None,
        )
        assert second_quote.amount == Decimal("100.00")
        assert second_quote.fee == Decimal("3.00")

        second_payment = await service.confirm(
            payer, second_quote.reference, "hc8-second-service-payment-key"
        )

        assert second_payment.status is PaymentStatus.COMPLETED
        assert second_payment.biller_code == "DEMOCO"
        assert second_payment.biller_reference == "DEMO-REF-1"
        assert second_payment.amount == Decimal("100.00")
        assert second_payment.fee == Decimal("3.00")
        assert len(DemoCoAdapter.instances) == 1
        assert adapter.inquiries == ["METER-1", "METER-1", "ACCT-2", "ACCT-2"]
        assert [request.payment_ref for request in adapter.payments] == [
            str(payment.reference),
            str(second_payment.reference),
        ]

        with sessions() as session:
            stored = session.scalar(select(Payment).where(Payment.reference == payment.reference))
            assert stored is not None
            assert stored.status is PaymentStatus.COMPLETED
            second_stored = session.scalar(
                select(Payment).where(Payment.reference == second_payment.reference)
            )
            assert second_stored is not None
            assert second_stored.status is PaymentStatus.COMPLETED
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()
