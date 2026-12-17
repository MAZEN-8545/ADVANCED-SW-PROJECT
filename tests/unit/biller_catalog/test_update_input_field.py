"""Service tests for updating service input fields (US-08)."""

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.biller_catalog import errors as catalog_errors
from app.biller_catalog.errors import CatalogError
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
        "identifier_field": "customer_reference",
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


def _update(session, field_id, **overrides) -> ServiceInputField:
    return CatalogService(session).update_input_field(field_id, **overrides)


def _stored(session, field_id) -> ServiceInputField:
    session.expire_all()
    return session.get(ServiceInputField, field_id)


def _field_count(session) -> int:
    return session.scalar(select(func.count()).select_from(ServiceInputField))


def _assert_error(excinfo, error_name: str) -> None:
    assert isinstance(excinfo.value, getattr(catalog_errors, error_name))


def _assert_unchanged(field: ServiceInputField) -> None:
    assert field.name == "meter_number"
    assert field.label == "Meter number"
    assert field.display_order == 1
    assert field.is_required is True


def test_update_input_field_changes_the_name(db_session):
    field = _add(db_session)

    updated = _update(db_session, field.id, name="account_number")

    assert updated is field
    assert updated.name == "account_number"
    assert _stored(db_session, field.id).name == "account_number"


def test_update_input_field_strips_name_whitespace(db_session):
    field = _add(db_session)

    _update(db_session, field.id, name="  account_number  ")

    assert _stored(db_session, field.id).name == "account_number"


def test_update_input_field_accepts_a_name_at_the_length_limit(db_session):
    field = _add(db_session)
    name = "n" * 64

    assert _update(db_session, field.id, name=name).name == name


def test_update_input_field_changes_the_label(db_session):
    field = _add(db_session)

    updated = _update(db_session, field.id, label="Account number")

    assert updated.label == "Account number"
    assert _stored(db_session, field.id).label == "Account number"


def test_update_input_field_strips_label_whitespace(db_session):
    field = _add(db_session)

    _update(db_session, field.id, label="  Account number  ")

    assert _stored(db_session, field.id).label == "Account number"


def test_update_input_field_accepts_a_label_at_the_length_limit(db_session):
    field = _add(db_session)
    label = "L" * 120

    assert _update(db_session, field.id, label=label).label == label


@pytest.mark.parametrize("display_order", [0, 5])
def test_update_input_field_changes_the_display_order(db_session, display_order):
    field = _add(db_session)

    updated = _update(db_session, field.id, display_order=display_order)

    assert updated.display_order == display_order
    assert _stored(db_session, field.id).display_order == display_order


def test_update_input_field_can_make_a_field_optional(db_session):
    field = _add(db_session)

    updated = _update(db_session, field.id, is_required=False)

    assert updated.is_required is False
    assert _stored(db_session, field.id).is_required is False


def test_update_input_field_can_make_a_field_required(db_session):
    field = _add(db_session, is_required=False)

    updated = _update(db_session, field.id, is_required=True)

    assert updated.is_required is True
    assert _stored(db_session, field.id).is_required is True


def test_update_input_field_changes_multiple_fields(db_session):
    field = _add(db_session)

    updated = _update(
        db_session,
        field.id,
        name="account_number",
        label="Account number",
        display_order=7,
        is_required=False,
    )

    assert updated.name == "account_number"
    assert updated.label == "Account number"
    assert updated.display_order == 7
    assert updated.is_required is False


def test_update_input_field_preserves_omitted_values(db_session):
    field = _add(db_session)

    updated = _update(db_session, field.id, label="Account number")

    assert updated.name == "meter_number"
    assert updated.label == "Account number"
    assert updated.display_order == 1
    assert updated.is_required is True


def test_update_input_field_preserves_an_omitted_optional_flag(db_session):
    field = _add(db_session, is_required=False)

    updated = _update(db_session, field.id, label="Account number")

    assert updated.is_required is False


@pytest.mark.parametrize("name", ["", "   ", "n" * 65])
def test_update_input_field_rejects_invalid_names(db_session, name):
    field = _add(db_session)

    with pytest.raises(CatalogError) as excinfo:
        _update(db_session, field.id, name=name, label="Account number")

    _assert_error(excinfo, "InvalidInputFieldNameError")
    _assert_unchanged(field)


@pytest.mark.parametrize("label", ["", "   ", "L" * 121])
def test_update_input_field_rejects_invalid_labels(db_session, label):
    field = _add(db_session)

    with pytest.raises(CatalogError) as excinfo:
        _update(db_session, field.id, name="account_number", label=label)

    _assert_error(excinfo, "InvalidInputFieldLabelError")
    _assert_unchanged(field)


@pytest.mark.parametrize("display_order", [-1, True, False, 1.5, "1", None])
def test_update_input_field_rejects_invalid_display_orders(db_session, display_order):
    field = _add(db_session)

    with pytest.raises(CatalogError) as excinfo:
        _update(
            db_session,
            field.id,
            name="account_number",
            label="Account number",
            display_order=display_order,
        )

    _assert_error(excinfo, "InvalidInputFieldDisplayOrderError")
    _assert_unchanged(field)


@pytest.mark.parametrize("is_required", [1, 0, "true", "false", None, 1.0, 0.0, []])
def test_update_input_field_rejects_non_boolean_is_required(db_session, is_required):
    field = _add(db_session)

    with pytest.raises(CatalogError) as excinfo:
        _update(db_session, field.id, name="account_number", is_required=is_required)

    _assert_error(excinfo, "InvalidInputFieldRequiredError")
    _assert_unchanged(field)


def test_update_input_field_requires_an_existing_field(db_session):
    with pytest.raises(CatalogError) as excinfo:
        _update(db_session, uuid4(), name="account_number")

    _assert_error(excinfo, "InputFieldNotFoundError")
    assert _field_count(db_session) == 0


def test_update_input_field_rejects_a_duplicate_name_in_the_same_service(db_session):
    service = _create_service(db_session)
    field = _add(db_session, service)
    _add(db_session, service, name="phone_number", label="Phone number", display_order=2)

    with pytest.raises(CatalogError) as excinfo:
        _update(db_session, field.id, name="phone_number", label="Duplicate label")

    _assert_error(excinfo, "InputFieldNameAlreadyExistsError")
    _assert_unchanged(field)


def test_update_input_field_detects_a_duplicate_after_whitespace_stripping(db_session):
    service = _create_service(db_session)
    field = _add(db_session, service)
    _add(db_session, service, name="phone_number", label="Phone number", display_order=2)

    with pytest.raises(CatalogError) as excinfo:
        _update(db_session, field.id, name="  phone_number  ")

    _assert_error(excinfo, "InputFieldNameAlreadyExistsError")
    _assert_unchanged(field)


def test_update_input_field_allows_the_same_name_in_another_service(db_session):
    biller = _biller(db_session)
    first = _create_service(db_session, biller)
    second = _create_service(
        db_session,
        biller,
        public_id="electroco-postpaid",
        name="Postpaid electricity",
    )
    _add(db_session, first, name="meter_number")
    field = _add(db_session, second, name="phone_number", label="Phone number")

    updated = _update(db_session, field.id, name="meter_number")

    assert updated.name == "meter_number"
    assert _stored(db_session, field.id).name == "meter_number"


def test_update_input_field_allows_keeping_its_own_name(db_session):
    field = _add(db_session)

    updated = _update(db_session, field.id, name="meter_number", label="Account number")

    assert updated.name == "meter_number"
    assert updated.label == "Account number"


def test_concurrent_duplicate_is_translated_and_session_stays_usable(db_session, monkeypatch):
    service = _create_service(db_session)
    field = _add(db_session, service)
    _add(db_session, service, name="phone_number", label="Phone number", display_order=2)

    original = CatalogService._input_field_id_for_name
    checks = 0

    def miss_the_existing_row_once(self, service_id, name):
        nonlocal checks
        checks += 1
        return None if checks == 1 else original(self, service_id, name)

    monkeypatch.setattr(CatalogService, "_input_field_id_for_name", miss_the_existing_row_once)

    with pytest.raises(CatalogError) as excinfo:
        _update(db_session, field.id, name="phone_number", label="Duplicate label")

    _assert_error(excinfo, "InputFieldNameAlreadyExistsError")
    assert checks == 2
    _assert_unchanged(field)
    assert _stored(db_session, field.id).name == "meter_number"

    updated = _update(db_session, field.id, label="Account number")
    assert updated.label == "Account number"


def test_no_op_update_does_not_flush(db_session, monkeypatch):
    field = _add(db_session)
    db_session.flush()
    calls = 0
    original = Session.flush

    def counting_flush(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Session, "flush", counting_flush)

    updated = _update(
        db_session,
        field.id,
        name=field.name,
        label=field.label,
        display_order=field.display_order,
        is_required=field.is_required,
    )

    assert updated is field
    assert calls == 0
    assert not db_session.dirty


def test_update_input_field_does_not_commit(db_session):
    field = _add(db_session)

    _update(db_session, field.id, name="account_number")
    db_session.rollback()

    assert _field_count(db_session) == 0


def test_input_field_not_found_error_shares_the_catalog_base():
    assert issubclass(catalog_errors.InputFieldNotFoundError, CatalogError)
