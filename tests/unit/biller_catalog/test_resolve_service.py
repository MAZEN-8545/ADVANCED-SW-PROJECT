"""Service tests for resolving a catalog service and its input fields (US-10/11)."""

from decimal import Decimal

import pytest

from app.biller_catalog import errors as catalog_errors
from app.biller_catalog.errors import CatalogError, ServiceNotFoundError
from app.biller_catalog.models import Biller, BillerCategory
from app.biller_catalog.service import CatalogService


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


def _resolve(session, public_id="electroco-prepaid", **fields):
    return CatalogService(session).resolve_service(public_id, fields)


def _standard_service(session):
    biller = _biller(session)
    service = _service(session, biller)
    _field(session, service, name="meter_number", label="Meter number", display_order=1)
    _field(
        session,
        service,
        name="phone_number",
        label="Phone number",
        display_order=2,
        is_required=True,
    )
    _field(
        session,
        service,
        name="nickname",
        label="Nickname",
        display_order=3,
        is_required=False,
    )
    return biller, service


def _assert_error(excinfo, error_name: str) -> None:
    assert isinstance(excinfo.value, getattr(catalog_errors, error_name))


def test_resolve_service_returns_active_service_details(db_session):
    biller, service = _standard_service(db_session)

    resolved = _resolve(db_session, meter_number=" 12345 ", phone_number="01000000000")

    assert type(resolved).__name__ == "ResolvedService"
    assert resolved.public_id == service.public_id
    assert resolved.name == "Prepaid electricity"
    assert resolved.biller_code == biller.code
    assert resolved.biller_name == biller.name
    assert resolved.identifier_field == "meter_number"
    assert resolved.customer_identifier == "12345"
    assert resolved.customer_sets_amount is False
    assert resolved.min_amount == Decimal("5.00")
    assert resolved.max_amount == Decimal("10000.00")
    assert resolved.fields == {
        "meter_number": "12345",
        "phone_number": "01000000000",
    }


def test_resolved_fields_cannot_be_modified(db_session):
    _standard_service(db_session)
    resolved = _resolve(db_session, meter_number="12345", phone_number="01000000000")

    with pytest.raises(TypeError):
        resolved.fields["meter_number"] = "99999"


def test_resolved_fields_remain_equal_to_a_dictionary(db_session):
    _standard_service(db_session)
    resolved = _resolve(db_session, meter_number="12345", phone_number="01000000000")

    assert resolved.fields["meter_number"] == "12345"
    assert resolved.fields == {
        "meter_number": "12345",
        "phone_number": "01000000000",
    }


def test_resolve_service_returns_customer_sets_amount(db_session):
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

    resolved = _resolve(
        db_session,
        public_id="topupnet-mobile",
        phone_number="01000000000",
    )

    assert resolved.customer_sets_amount is True


def test_resolve_service_keeps_optional_fields_when_supplied(db_session):
    _standard_service(db_session)

    resolved = _resolve(
        db_session,
        meter_number="12345",
        phone_number="01000000000",
        nickname="  Home  ",
    )

    assert resolved.fields["nickname"] == "Home"


def test_resolve_service_omits_empty_optional_fields(db_session):
    _standard_service(db_session)

    resolved = _resolve(
        db_session,
        meter_number="12345",
        phone_number="01000000000",
        nickname="   ",
    )

    assert "nickname" not in resolved.fields


def test_resolve_service_requires_all_required_fields(db_session):
    _standard_service(db_session)

    with pytest.raises(CatalogError) as excinfo:
        _resolve(db_session, meter_number="12345")

    _assert_error(excinfo, "MissingInputFieldError")
    assert str(excinfo.value) == "phone_number is required"


def test_resolve_service_rejects_empty_required_values(db_session):
    _standard_service(db_session)

    with pytest.raises(CatalogError) as excinfo:
        _resolve(db_session, meter_number="12345", phone_number="   ")

    _assert_error(excinfo, "MissingInputFieldError")
    assert str(excinfo.value) == "phone_number is required"


def test_resolve_service_requires_the_identifier_field(db_session):
    _standard_service(db_session)

    with pytest.raises(CatalogError) as excinfo:
        _resolve(db_session, phone_number="01000000000")

    _assert_error(excinfo, "MissingInputFieldError")
    assert str(excinfo.value) == "meter_number is required"


def test_resolve_service_requires_an_identifier_configured_as_optional(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)
    field = _field(db_session, service, name="meter_number")
    field.is_required = False
    db_session.flush()

    with pytest.raises(CatalogError) as excinfo:
        _resolve(db_session)

    _assert_error(excinfo, "InvalidServiceIdentifierFieldError")


def test_resolve_service_rejects_the_identifier_without_a_configured_field(db_session):
    biller = _biller(db_session)
    _service(db_session, biller)

    with pytest.raises(CatalogError) as excinfo:
        _resolve(db_session, meter_number=" 999 ")

    _assert_error(excinfo, "InvalidServiceIdentifierFieldError")


def test_resolve_service_rejects_unknown_fields(db_session):
    _standard_service(db_session)

    with pytest.raises(CatalogError) as excinfo:
        _resolve(
            db_session,
            meter_number="12345",
            phone_number="01000000000",
            typo_field="value",
        )

    _assert_error(excinfo, "UnknownInputFieldError")
    assert "typo_field" in str(excinfo.value)


def test_resolve_service_rejects_a_field_from_another_service(db_session):
    biller = _biller(db_session)
    first = _service(db_session, biller, public_id="electroco-prepaid")
    second = _service(
        db_session,
        biller,
        public_id="electroco-postpaid",
        name="Postpaid electricity",
    )
    _field(db_session, first, name="meter_number")
    _field(db_session, second, name="account_number")

    with pytest.raises(CatalogError) as excinfo:
        _resolve(db_session, meter_number="12345", account_number="A-1")

    _assert_error(excinfo, "UnknownInputFieldError")
    assert "account_number" in str(excinfo.value)


def test_resolve_service_rejects_a_missing_service(db_session):
    with pytest.raises(ServiceNotFoundError):
        _resolve(db_session, "missing-service", meter_number="12345")


def test_resolve_service_rejects_an_inactive_service(db_session):
    biller = _biller(db_session)
    _service(db_session, biller, active=False)

    with pytest.raises(CatalogError) as excinfo:
        _resolve(db_session, meter_number="12345")

    _assert_error(excinfo, "ServiceInactiveError")


def test_resolve_service_rejects_an_inactive_biller(db_session):
    biller = _biller(db_session, active=False)
    _service(db_session, biller)

    with pytest.raises(CatalogError) as excinfo:
        _resolve(db_session, meter_number="12345")

    _assert_error(excinfo, "BillerInactiveError")


def test_resolve_service_checks_the_biller_before_the_service(db_session):
    biller = _biller(db_session, active=False)
    _service(db_session, biller, active=False)

    with pytest.raises(CatalogError) as excinfo:
        _resolve(db_session, meter_number="12345")

    _assert_error(excinfo, "BillerInactiveError")


def test_resolve_service_identifies_the_right_biller(db_session):
    first = _biller(db_session, code="ELECTROCO", name="ElectroCo")
    second = _biller(
        db_session,
        code="AQUACO",
        name="AquaCo",
        category=BillerCategory.WATER,
    )
    _service(db_session, first, public_id="electroco-prepaid")
    second_service = _service(
        db_session,
        second,
        public_id="aquaco-water",
        name="Water bill",
        identifier_field="account_number",
    )
    _field(db_session, second_service, name="account_number", label="Account number")

    resolved = _resolve(db_session, public_id="aquaco-water", account_number="A-1")

    assert resolved.biller_code == "AQUACO"
    assert resolved.biller_name == "AquaCo"
    assert resolved.public_id == "aquaco-water"
    assert resolved.fields == {"account_number": "A-1"}


def test_resolve_service_does_not_mutate_the_session(db_session):
    _standard_service(db_session)
    db_session.flush()
    new_before = set(db_session.new)
    dirty_before = set(db_session.dirty)
    deleted_before = set(db_session.deleted)

    _resolve(db_session, meter_number="12345", phone_number="01000000000")

    assert set(db_session.new) == new_before
    assert set(db_session.dirty) == dirty_before
    assert set(db_session.deleted) == deleted_before


@pytest.mark.parametrize(
    "error_name",
    [
        "BillerInactiveError",
        "MissingInputFieldError",
        "ServiceInactiveError",
        "UnknownInputFieldError",
    ],
)
def test_resolution_errors_share_the_catalog_base(error_name):
    assert issubclass(getattr(catalog_errors, error_name), CatalogError)
