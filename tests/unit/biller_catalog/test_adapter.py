"""Contract tests for the CatalogPort adapter (US-11)."""

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.biller_catalog import adapter as adapter_module
from app.biller_catalog.adapter import CatalogAdapter
from app.biller_catalog.models import Biller, BillerCategory
from app.biller_catalog.service import CatalogService
from app.payment_processing import PayableService, PaymentError


def _biller(
    session,
    *,
    code="ELECTROCO",
    name="ElectroCo",
    category=BillerCategory.ELECTRICITY,
    active=True,
) -> Biller:
    biller = CatalogService(session).create_biller(code=code, name=name, category=category)
    if not active:
        CatalogService(session).set_biller_active(biller.id, False)
    return biller


def _service(
    session,
    biller,
    *,
    public_id="electroco-prepaid",
    name="Prepaid electricity",
    identifier_field="meter_number",
    customer_sets_amount=False,
    active=True,
):
    service = CatalogService(session).create_service(
        biller.id,
        public_id=public_id,
        name=name,
        identifier_field=identifier_field,
        min_amount=Decimal("5.00"),
        max_amount=Decimal("10000.00"),
        customer_sets_amount=customer_sets_amount,
    )
    if not active:
        CatalogService(session).set_service_active(service.id, False)
    return service


def _field(
    session,
    service,
    *,
    name="meter_number",
    label="Meter number",
    display_order=1,
    is_required=True,
):
    return CatalogService(session).add_input_field(
        service.id,
        name=name,
        label=label,
        display_order=display_order,
        is_required=is_required,
    )


def _standard_service(session):
    biller = _biller(session)
    service = _service(session, biller)
    _field(session, service, name="meter_number", display_order=1)
    _field(session, service, name="phone_number", display_order=2)
    return biller, service


def _assert_payment_error(session, service_id, fields, *, status_code, detail):
    with pytest.raises(PaymentError) as excinfo:
        CatalogAdapter().payable(session, service_id, fields)
    assert (excinfo.value.status_code, str(excinfo.value)) == (status_code, detail)


def test_payable_uses_the_caller_session_and_delegates_resolution(db_session, monkeypatch):
    expected = PayableService(
        service_id="electroco-prepaid",
        biller_code="ELECTROCO",
        customer_identifier="12345",
        customer_sets_amount=False,
    )
    calls = []

    class SpyCatalogService:
        def __init__(self, session):
            calls.append(("init", session))

        def resolve_payable(self, service_id, fields):
            calls.append(("resolve", service_id, fields))
            return expected

    monkeypatch.setattr(adapter_module, "CatalogService", SpyCatalogService)
    fields = {"meter_number": "12345"}

    result = CatalogAdapter().payable(
        session=db_session,
        service_id="electroco-prepaid",
        fields=fields,
    )

    assert result is expected
    assert calls == [
        ("init", db_session),
        ("resolve", "electroco-prepaid", fields),
    ]


@pytest.mark.parametrize("customer_sets_amount", [False, True])
def test_payable_returns_the_exact_contract_dto(db_session, customer_sets_amount):
    biller = _biller(
        db_session,
        code="AQUACO",
        name="AquaCo",
        category=BillerCategory.WATER,
    )
    service = _service(
        db_session,
        biller,
        public_id="aquaco-water",
        name="Water bill",
        identifier_field="account_number",
        customer_sets_amount=customer_sets_amount,
    )
    _field(db_session, service, name="account_number")

    payable = CatalogAdapter().payable(
        db_session,
        "aquaco-water",
        {"account_number": "  A-100  "},
    )

    assert payable == PayableService(
        service_id="aquaco-water",
        biller_code="AQUACO",
        customer_identifier="A-100",
        customer_sets_amount=customer_sets_amount,
    )
    assert payable.service_id != str(service.id)


def test_missing_service_maps_to_404(db_session):
    _assert_payment_error(
        db_session,
        "missing-service",
        {},
        status_code=404,
        detail="service not found",
    )


def test_inactive_biller_maps_to_409(db_session):
    biller = _biller(db_session, active=False)
    _service(db_session, biller)

    _assert_payment_error(
        db_session,
        "electroco-prepaid",
        {"meter_number": "12345"},
        status_code=409,
        detail="biller unavailable",
    )


def test_inactive_service_maps_to_409(db_session):
    biller = _biller(db_session)
    _service(db_session, biller, active=False)

    _assert_payment_error(
        db_session,
        "electroco-prepaid",
        {"meter_number": "12345"},
        status_code=409,
        detail="biller unavailable",
    )


def test_missing_required_field_maps_to_422(db_session):
    _standard_service(db_session)

    _assert_payment_error(
        db_session,
        "electroco-prepaid",
        {"meter_number": "12345"},
        status_code=422,
        detail="phone_number is required",
    )


def test_unknown_field_maps_to_422(db_session):
    _standard_service(db_session)

    _assert_payment_error(
        db_session,
        "electroco-prepaid",
        {
            "meter_number": "12345",
            "phone_number": "01000000000",
            "typo_field": "value",
        },
        status_code=422,
        detail="unknown input field: typo_field",
    )


def test_resolution_failure_leaves_the_caller_session_usable(db_session):
    _standard_service(db_session)
    adapter = CatalogAdapter()

    with pytest.raises(PaymentError):
        adapter.payable(db_session, "electroco-prepaid", {"meter_number": "12345"})

    payable = adapter.payable(
        db_session,
        "electroco-prepaid",
        {"meter_number": "12345", "phone_number": "01000000000"},
    )

    assert payable.customer_identifier == "12345"


def test_payable_does_not_commit_or_roll_back_the_caller_transaction(db_session):
    _standard_service(db_session)
    biller_count = db_session.scalar(select(func.count()).select_from(Biller))
    assert biller_count == 1

    CatalogAdapter().payable(
        db_session,
        "electroco-prepaid",
        {"meter_number": "12345", "phone_number": "01000000000"},
    )

    assert db_session.scalar(select(func.count()).select_from(Biller)) == biller_count
    assert db_session.in_transaction()
    db_session.rollback()
    assert db_session.scalar(select(func.count()).select_from(Biller)) == 0
