"""Idempotent demo catalog seeding matches the compose mock billers."""

from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.biller_catalog.adapter import CatalogAdapter
from app.biller_catalog.demo_seed import DEMO_BILLERS, seed_demo_catalog
from app.biller_catalog.models import Biller, BillerService, ServiceInputField
from app.biller_catalog.service import CatalogService
from app.fees_commissions.cache import FeeConfigCache
from app.fees_commissions.repository import FeeConfigRepository
from app.fees_commissions.service import ConfiguredFeeService
from app.payment_processing.contracts import Principal
from app.shared.db import Base


def _session() -> Session:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    return Session(engine, expire_on_commit=False)


def test_seed_demo_catalog_creates_visible_services_and_is_idempotent():
    session = _session()
    try:
        seed_demo_catalog(session)
        session.commit()

        first_ids = (
            set(session.scalars(select(Biller.id))),
            set(session.scalars(select(BillerService.id))),
            set(session.scalars(select(ServiceInputField.id))),
        )
        assert len(first_ids[0]) == 3
        assert len(first_ids[1]) == 3
        assert len(first_ids[2]) == 3

        visible = CatalogService(session).list_active_billers()
        assert [biller.code for biller in visible] == ["AQUACO", "ELECTROCO", "TOPUPNET"]
        services = {
            service.public_id: (biller.code, service)
            for biller in visible
            for service in biller.services
        }
        assert set(services) == {spec.service.public_id for spec in DEMO_BILLERS}
        assert services["electroco-prepaid"][1].customer_sets_amount is False
        assert services["topupnet-mobile"][1].customer_sets_amount is True

        resolved = CatalogService(session).resolve_service(
            "electroco-prepaid", {"meter_number": "12345678"}
        )
        assert resolved.biller_code == "ELECTROCO"
        assert resolved.customer_identifier == "12345678"

        seed_demo_catalog(session)
        session.commit()

        assert first_ids == (
            set(session.scalars(select(Biller.id))),
            set(session.scalars(select(BillerService.id))),
            set(session.scalars(select(ServiceInputField.id))),
        )
        assert session.scalar(select(func.count()).select_from(Biller)) == 3
        assert session.scalar(select(func.count()).select_from(BillerService)) == 3
        assert session.scalar(select(func.count()).select_from(ServiceInputField)) == 3
    finally:
        session.close()


def test_seeded_demo_services_can_be_quoted_with_default_fee_rules():
    session = _session()
    try:
        seed_demo_catalog(session)
        session.flush()
        repository = FeeConfigRepository()
        fees = ConfiguredFeeService(repository, FeeConfigCache(repository))
        payer = Principal(account_id=uuid4(), role="customer")
        fields = {
            "electroco-prepaid": {"meter_number": "12345678"},
            "aquaco-water": {"meter_number": "12345678"},
            "topupnet-mobile": {"phone_number": "01000000001"},
        }
        catalog = CatalogAdapter()
        for demo in DEMO_BILLERS:
            service = demo.service
            payable = catalog.payable(session, service.public_id, fields[service.public_id])
            quote = fees.quote(session, payable, Decimal("100.00"), payer)
            expected_fee = (
                Decimal("2.50") if service.public_id != "topupnet-mobile" else Decimal("1.50")
            )
            assert quote.fee == expected_fee
            assert quote.commission == Decimal("0.00")
    finally:
        session.close()
