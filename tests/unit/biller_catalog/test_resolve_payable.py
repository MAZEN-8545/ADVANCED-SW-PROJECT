"""Service tests for resolving a service into the Payment contract (US-11)."""

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.biller_catalog.errors import (
    BillerInactiveError,
    MissingInputFieldError,
    ServiceInactiveError,
    ServiceNotFoundError,
    UnknownInputFieldError,
)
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


def _payable(session, public_id="electroco-prepaid", **fields):
    return CatalogService(session).resolve_payable(public_id, fields)


def _standard_service(session):
    biller = _biller(session)
    service = _service(session, biller)
    _field(session, service, name="meter_number", display_order=1)
    _field(session, service, name="phone_number", display_order=2)
    return biller, service


def test_resolve_payable_returns_the_fixed_bill_contract(db_session):
    _standard_service(db_session)

    payable = _payable(db_session, meter_number=" 12345 ", phone_number="01000000000")

    assert payable == PayableService(
        service_id="electroco-prepaid",
        biller_code="ELECTROCO",
        customer_identifier="12345",
        customer_sets_amount=False,
    )


def test_resolve_payable_marks_customer_provided_amounts(db_session):
    biller = _biller(
        db_session,
        code="TOPUPNET",
        name="TopUpNet",
        category=BillerCategory.MOBILE,
    )
    service = _service(
        db_session,
        biller,
        public_id="topupnet-mobile",
        name="Mobile top-up",
        identifier_field="phone_number",
        customer_sets_amount=True,
    )
    _field(db_session, service, name="phone_number", label="Phone number")

    payable = _payable(db_session, public_id="topupnet-mobile", phone_number="01000000000")

    assert payable == PayableService(
        service_id="topupnet-mobile",
        biller_code="TOPUPNET",
        customer_identifier="01000000000",
        customer_sets_amount=True,
    )


def test_resolve_payable_uses_the_public_service_id_not_the_uuid(db_session):
    _, service = _standard_service(db_session)

    payable = _payable(db_session, meter_number="12345", phone_number="01000000000")

    assert payable.service_id == service.public_id
    assert payable.service_id != str(service.id)


def test_resolve_payable_uses_the_correct_biller_code(db_session):
    first = _biller(db_session, code="ELECTROCO", name="ElectroCo")
    second = _biller(
        db_session,
        code="AQUACO",
        name="AquaCo",
        category=BillerCategory.WATER,
    )
    _service(db_session, first, public_id="electroco-prepaid")
    water_service = _service(
        db_session,
        second,
        public_id="aquaco-water",
        name="Water bill",
        identifier_field="account_number",
    )
    _field(db_session, water_service, name="account_number", label="Account number")

    payable = _payable(db_session, public_id="aquaco-water", account_number="A-1")

    assert payable.biller_code == "AQUACO"
    assert payable.customer_identifier == "A-1"


def test_resolve_payable_extracts_the_configured_identifier(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller, identifier_field="phone_number")
    _field(db_session, service, name="meter_number", display_order=1)
    _field(db_session, service, name="phone_number", display_order=2)

    payable = _payable(
        db_session,
        meter_number="12345",
        phone_number="01000000000",
    )

    assert payable.customer_identifier == "01000000000"


def test_missing_service_maps_to_404(db_session):
    with pytest.raises(PaymentError) as excinfo:
        _payable(db_session, "missing-service", meter_number="12345")

    assert excinfo.value.status_code == 404
    assert str(excinfo.value) == "service not found"
    assert isinstance(excinfo.value.__cause__, ServiceNotFoundError)


def test_inactive_service_maps_to_409(db_session):
    biller = _biller(db_session)
    _service(db_session, biller, active=False)

    with pytest.raises(PaymentError) as excinfo:
        _payable(db_session, meter_number="12345")

    assert excinfo.value.status_code == 409
    assert str(excinfo.value) == "biller unavailable"
    assert isinstance(excinfo.value.__cause__, ServiceInactiveError)


def test_inactive_biller_maps_to_409(db_session):
    biller = _biller(db_session, active=False)
    _service(db_session, biller)

    with pytest.raises(PaymentError) as excinfo:
        _payable(db_session, meter_number="12345")

    assert excinfo.value.status_code == 409
    assert str(excinfo.value) == "biller unavailable"
    assert isinstance(excinfo.value.__cause__, BillerInactiveError)


def test_missing_required_field_maps_to_422(db_session):
    _standard_service(db_session)

    with pytest.raises(PaymentError) as excinfo:
        _payable(db_session, meter_number="12345")

    assert excinfo.value.status_code == 422
    assert str(excinfo.value) == "phone_number is required"
    assert isinstance(excinfo.value.__cause__, MissingInputFieldError)


def test_empty_required_field_maps_to_422(db_session):
    _standard_service(db_session)

    with pytest.raises(PaymentError) as excinfo:
        _payable(db_session, meter_number="   ", phone_number="01000000000")

    assert excinfo.value.status_code == 422
    assert str(excinfo.value) == "meter_number is required"


def test_unknown_field_maps_to_422(db_session):
    _standard_service(db_session)

    with pytest.raises(PaymentError) as excinfo:
        _payable(
            db_session,
            meter_number="12345",
            phone_number="01000000000",
            typo_field="value",
        )

    assert excinfo.value.status_code == 422
    assert "unknown input field: typo_field" in str(excinfo.value)
    assert isinstance(excinfo.value.__cause__, UnknownInputFieldError)


def test_resolve_payable_leaves_the_session_usable_after_an_error(db_session):
    _standard_service(db_session)

    with pytest.raises(PaymentError):
        _payable(db_session, meter_number="12345")

    payable = _payable(db_session, meter_number="12345", phone_number="01000000000")

    assert payable.customer_identifier == "12345"


def test_resolve_payable_does_not_mutate_the_session(db_session):
    _standard_service(db_session)
    db_session.flush()
    new_before = set(db_session.new)
    dirty_before = set(db_session.dirty)
    deleted_before = set(db_session.deleted)

    _payable(db_session, meter_number="12345", phone_number="01000000000")

    assert set(db_session.new) == new_before
    assert set(db_session.dirty) == dirty_before
    assert set(db_session.deleted) == deleted_before


def test_resolve_payable_does_not_commit(db_session):
    _standard_service(db_session)

    _payable(db_session, meter_number="12345", phone_number="01000000000")
    db_session.rollback()

    assert db_session.scalar(select(func.count()).select_from(Biller)) == 0
