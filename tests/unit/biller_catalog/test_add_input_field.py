"""Service tests for adding service input fields (US-08)."""

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.biller_catalog import errors as catalog_errors
from app.biller_catalog.errors import CatalogError, ServiceNotFoundError
from app.biller_catalog.models import (
    Biller,
    BillerCategory,
    BillerService,
    ServiceInputField,
)
from app.biller_catalog.service import CatalogService


def _biller(session) -> Biller:
    return CatalogService(session).create_biller(
        code="ELECTROCO",
        name="ElectroCo",
        category=BillerCategory.ELECTRICITY,
    )


def _create_service(session, biller=None, **overrides) -> BillerService:
    if biller is None:
        biller = _biller(session)
    values = {
        "public_id": "electroco-prepaid",
        "name": "Prepaid electricity",
        "identifier_field": "meter_number",
        "min_amount": Decimal("5.00"),
        "max_amount": Decimal("10000.00"),
    }
    values.update(overrides)
    return CatalogService(session).create_service(biller.id, **values)


def _add(session, service=None, **overrides) -> ServiceInputField:
    if service is None:
        service = _create_service(session)
    values = {
        "name": "meter_number",
        "label": "Meter number",
        "display_order": 1,
    }
    values.update(overrides)
    return CatalogService(session).add_input_field(service.id, **values)


def _stored(session, field_id) -> ServiceInputField:
    session.expire_all()
    return session.get(ServiceInputField, field_id)


def _field_count(session) -> int:
    return session.scalar(select(func.count()).select_from(ServiceInputField))


def _assert_error(excinfo, error_name: str) -> None:
    assert isinstance(excinfo.value, getattr(catalog_errors, error_name))


def test_add_input_field_creates_and_flushes_the_field(db_session):
    service = _create_service(db_session)

    field = _add(db_session, service)

    assert field.id is not None
    assert field.service_id == service.id
    stored = _stored(db_session, field.id)
    assert stored.name == "meter_number"
    assert stored.label == "Meter number"
    assert stored.display_order == 1
    assert stored.is_required is True
    assert _field_count(db_session) == 1


def test_add_input_field_defaults_to_first_and_required(db_session):
    service = _create_service(db_session)

    field = CatalogService(db_session).add_input_field(
        service.id, name="meter_number", label="Meter number"
    )

    assert field.display_order == 0
    assert field.is_required is True


def test_add_input_field_can_be_optional(db_session):
    service = _create_service(db_session)

    field = _add(db_session, service, name="phone_number", label="Phone number", is_required=False)

    assert field.is_required is False
    assert _stored(db_session, field.id).is_required is False


@pytest.mark.parametrize(
    "is_required",
    [1, 0, "true", "false", None, 1.0, 0.0, []],
)
def test_add_input_field_rejects_non_boolean_is_required(db_session, is_required):
    service = _create_service(db_session)

    with pytest.raises(CatalogError) as excinfo:
        _add(db_session, service, is_required=is_required)

    _assert_error(excinfo, "InvalidInputFieldRequiredError")
    assert _field_count(db_session) == 0


def test_add_input_field_strips_name_and_label_whitespace(db_session):
    service = _create_service(db_session)

    field = _add(db_session, service, name="  meter_number  ", label="  Meter number  ")

    stored = _stored(db_session, field.id)
    assert stored.name == "meter_number"
    assert stored.label == "Meter number"


def test_add_input_field_accepts_the_column_length_limits(db_session):
    service = _create_service(db_session)
    name = "n" * 64
    label = "L" * 120

    field = _add(db_session, service, name=name, label=label)

    stored = _stored(db_session, field.id)
    assert stored.name == name
    assert stored.label == label


@pytest.mark.parametrize("display_order", [0, 1, 10])
def test_add_input_field_accepts_non_negative_display_orders(db_session, display_order):
    service = _create_service(db_session)

    assert _add(db_session, service, display_order=display_order).display_order == display_order


@pytest.mark.parametrize("name", ["", "   ", "n" * 65])
def test_add_input_field_rejects_invalid_names(db_session, name):
    service = _create_service(db_session)

    with pytest.raises(CatalogError) as excinfo:
        _add(db_session, service, name=name)

    _assert_error(excinfo, "InvalidInputFieldNameError")
    assert _field_count(db_session) == 0


@pytest.mark.parametrize("label", ["", "   ", "L" * 121])
def test_add_input_field_rejects_invalid_labels(db_session, label):
    service = _create_service(db_session)

    with pytest.raises(CatalogError) as excinfo:
        _add(db_session, service, label=label)

    _assert_error(excinfo, "InvalidInputFieldLabelError")
    assert _field_count(db_session) == 0


@pytest.mark.parametrize("display_order", [-1, True, False, 1.5, "1", None])
def test_add_input_field_rejects_non_integer_or_negative_display_orders(db_session, display_order):
    service = _create_service(db_session)

    with pytest.raises(CatalogError) as excinfo:
        _add(db_session, service, display_order=display_order)

    _assert_error(excinfo, "InvalidInputFieldDisplayOrderError")
    assert _field_count(db_session) == 0


def test_add_input_field_requires_an_existing_service(db_session):
    with pytest.raises(ServiceNotFoundError):
        CatalogService(db_session).add_input_field(
            uuid4(), name="meter_number", label="Meter number"
        )

    assert _field_count(db_session) == 0


def test_add_input_field_rejects_a_duplicate_name_in_the_same_service(db_session):
    service = _create_service(db_session)
    _add(db_session, service)

    with pytest.raises(CatalogError) as excinfo:
        _add(db_session, service, label="Another label")

    _assert_error(excinfo, "InputFieldNameAlreadyExistsError")
    assert _field_count(db_session) == 1


def test_add_input_field_detects_a_duplicate_after_whitespace_stripping(db_session):
    service = _create_service(db_session)
    _add(db_session, service)

    with pytest.raises(CatalogError) as excinfo:
        _add(db_session, service, name="  meter_number  ", label="Another label")

    _assert_error(excinfo, "InputFieldNameAlreadyExistsError")
    assert _field_count(db_session) == 1


def test_add_input_field_allows_the_same_name_in_another_service(db_session):
    biller = _biller(db_session)
    first = _create_service(db_session, biller)
    second = _create_service(
        db_session,
        biller,
        public_id="electroco-postpaid",
        name="Postpaid electricity",
    )
    _add(db_session, first)

    field = _add(db_session, second)

    assert field.service_id == second.id
    assert _field_count(db_session) == 2


def test_concurrent_duplicate_is_translated_and_session_stays_usable(db_session, monkeypatch):
    service = _create_service(db_session)
    _add(db_session, service, name="meter_number")

    original = CatalogService._input_field_id_for_name
    checks = 0

    def miss_the_existing_row_once(self, service_id, name):
        nonlocal checks
        checks += 1
        return None if checks == 1 else original(self, service_id, name)

    monkeypatch.setattr(CatalogService, "_input_field_id_for_name", miss_the_existing_row_once)

    with pytest.raises(CatalogError) as excinfo:
        _add(db_session, service, name="meter_number", label="Duplicate")

    _assert_error(excinfo, "InputFieldNameAlreadyExistsError")
    assert checks == 2
    assert _field_count(db_session) == 1

    phone = _add(db_session, service, name="phone_number", label="Phone number")

    assert phone.id is not None
    assert _field_count(db_session) == 2


def test_add_input_field_does_not_commit(db_session):
    _add(db_session)

    db_session.rollback()

    assert _field_count(db_session) == 0


def test_duplicate_error_shares_the_catalog_base():
    assert issubclass(catalog_errors.InputFieldNameAlreadyExistsError, CatalogError)
