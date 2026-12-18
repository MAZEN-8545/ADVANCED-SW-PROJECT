"""Service tests for removing service input fields (US-08)."""

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.biller_catalog.errors import InputFieldNotFoundError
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
        "identifier_field": "account_number",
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


def _remove(session, field_id) -> ServiceInputField:
    return CatalogService(session).remove_input_field(field_id)


def _stored(session, field_id) -> ServiceInputField | None:
    session.expire_all()
    return session.get(ServiceInputField, field_id)


def _field_count(session) -> int:
    return session.scalar(select(func.count()).select_from(ServiceInputField))


def test_remove_input_field_deletes_the_field(db_session):
    field = _add(db_session)

    removed = _remove(db_session, field.id)

    assert removed is field
    assert _field_count(db_session) == 0
    assert _stored(db_session, field.id) is None


def test_remove_input_field_returns_the_removed_values(db_session):
    field = _add(db_session)

    removed = _remove(db_session, field.id)

    assert removed.name == "meter_number"
    assert removed.label == "Meter number"
    assert removed.display_order == 1
    assert removed.is_required is True


def test_remove_input_field_leaves_other_fields(db_session):
    service = _create_service(db_session)
    field = _add(db_session, service)
    sibling = _add(db_session, service, name="phone_number", label="Phone number", display_order=2)

    _remove(db_session, field.id)
    db_session.expire_all()

    assert _field_count(db_session) == 1
    assert db_session.get(ServiceInputField, sibling.id) is not None


def test_remove_input_field_leaves_the_service_and_biller(db_session):
    biller = _biller(db_session)
    service = _create_service(db_session, biller)
    field = _add(db_session, service)

    _remove(db_session, field.id)
    db_session.expire_all()

    assert db_session.get(BillerService, service.id) is not None
    assert db_session.get(Biller, biller.id) is not None


def test_remove_input_field_leaves_the_same_name_in_another_service(db_session):
    biller = _biller(db_session)
    first = _create_service(db_session, biller)
    second = _create_service(
        db_session,
        biller,
        public_id="electroco-postpaid",
        name="Postpaid electricity",
    )
    field = _add(db_session, first)
    other = _add(db_session, second, name="meter_number")

    _remove(db_session, field.id)
    db_session.expire_all()

    assert _field_count(db_session) == 1
    assert db_session.get(ServiceInputField, other.id) is not None


def test_remove_input_field_frees_the_name_for_reuse(db_session):
    service = _create_service(db_session)
    field = _add(db_session, service)

    _remove(db_session, field.id)
    replacement = _add(db_session, service, name="meter_number", label="Meter again")

    assert replacement.id != field.id
    assert _field_count(db_session) == 1
    assert _stored(db_session, replacement.id).name == "meter_number"


def test_remove_input_field_requires_an_existing_field(db_session):
    with pytest.raises(InputFieldNotFoundError):
        _remove(db_session, uuid4())

    assert _field_count(db_session) == 0


def test_removing_the_same_field_twice_raises_not_found(db_session):
    field = _add(db_session)
    _remove(db_session, field.id)

    with pytest.raises(InputFieldNotFoundError):
        _remove(db_session, field.id)

    assert _field_count(db_session) == 0


def test_remove_input_field_keeps_the_session_usable(db_session):
    service = _create_service(db_session)
    field = _add(db_session, service)
    sibling = _add(db_session, service, name="phone_number", label="Phone number", display_order=2)

    _remove(db_session, field.id)
    updated = CatalogService(db_session).update_input_field(
        sibling.id, label="Updated phone number"
    )

    assert updated.label == "Updated phone number"
    assert _field_count(db_session) == 1


def test_remove_input_field_does_not_commit(db_session):
    field = _add(db_session)
    db_session.commit()

    _remove(db_session, field.id)
    db_session.rollback()
    db_session.expire_all()

    assert db_session.get(ServiceInputField, field.id) is not None
    assert _field_count(db_session) == 1
