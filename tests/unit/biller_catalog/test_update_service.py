"""Service tests for updating biller services (US-08)."""

from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.biller_catalog import errors as catalog_errors
from app.biller_catalog.errors import (
    CatalogError,
    InvalidServiceAmountError,
    InvalidServiceIdentifierFieldError,
    InvalidServiceNameError,
)
from app.biller_catalog.models import Biller, BillerCategory, BillerService
from app.biller_catalog.service import CatalogService


def _biller(session) -> Biller:
    return CatalogService(session).create_biller(
        code="ELECTROCO",
        name="ElectroCo",
        category=BillerCategory.ELECTRICITY,
    )


def _create(session, biller=None, **overrides) -> BillerService:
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


def _stored(session, service_id) -> BillerService:
    session.expire_all()
    return session.get(BillerService, service_id)


def _service_count(session) -> int:
    return session.scalar(select(func.count()).select_from(BillerService))


def _with_old_timestamp(session, service) -> datetime:
    old = datetime(2000, 1, 1)
    service.updated_at = old
    session.flush()
    return old


def test_update_service_changes_the_name(db_session):
    service = _create(db_session)

    updated = CatalogService(db_session).update_service(service.id, name="Postpaid electricity")

    assert updated is service
    assert _stored(db_session, service.id).name == "Postpaid electricity"


def test_update_service_strips_name_whitespace(db_session):
    service = _create(db_session)

    CatalogService(db_session).update_service(service.id, name="  Postpaid electricity  ")
    db_session.expire_all()

    assert db_session.get(BillerService, service.id).name == "Postpaid electricity"


def test_update_service_accepts_a_name_at_the_length_limit(db_session):
    service = _create(db_session)
    name = "N" * 120

    assert CatalogService(db_session).update_service(service.id, name=name).name == name


@pytest.mark.parametrize("name", ["", "   ", "N" * 121])
def test_update_service_rejects_invalid_names(db_session, name):
    service = _create(db_session)

    with pytest.raises(InvalidServiceNameError):
        CatalogService(db_session).update_service(service.id, name=name)

    assert service.name == "Prepaid electricity"


def test_update_service_changes_the_identifier_field(db_session):
    service = _create(db_session)
    catalog = CatalogService(db_session)
    catalog.add_input_field(service.id, name="meter_number", label="Meter number")
    catalog.add_input_field(
        service.id, name="account_number", label="Account number", display_order=2
    )

    updated = catalog.update_service(service.id, identifier_field="account_number")

    assert updated.identifier_field == "account_number"
    assert _stored(db_session, service.id).identifier_field == "account_number"


def test_update_service_strips_identifier_field_whitespace(db_session):
    service = _create(db_session)
    catalog = CatalogService(db_session)
    catalog.add_input_field(service.id, name="account_number", label="Account number")

    catalog.update_service(service.id, identifier_field="  account_number  ")
    db_session.expire_all()

    assert db_session.get(BillerService, service.id).identifier_field == "account_number"


def test_update_service_accepts_an_identifier_field_at_the_length_limit(db_session):
    service = _create(db_session)
    identifier_field = "i" * 64
    catalog = CatalogService(db_session)
    catalog.add_input_field(service.id, name=identifier_field, label="Identifier")

    updated = catalog.update_service(service.id, identifier_field=identifier_field)

    assert updated.identifier_field == identifier_field


@pytest.mark.parametrize("identifier_field", ["", "   ", "i" * 65])
def test_update_service_rejects_invalid_identifier_fields(db_session, identifier_field):
    service = _create(db_session)

    with pytest.raises(InvalidServiceIdentifierFieldError):
        CatalogService(db_session).update_service(service.id, identifier_field=identifier_field)

    assert service.identifier_field == "meter_number"


def test_update_service_changes_the_minimum_amount(db_session):
    service = _create(db_session)

    updated = CatalogService(db_session).update_service(service.id, min_amount=Decimal("10.00"))

    assert updated.min_amount == Decimal("10.00")
    assert updated.max_amount == Decimal("10000.00")


def test_update_service_changes_the_maximum_amount(db_session):
    service = _create(db_session)

    updated = CatalogService(db_session).update_service(service.id, max_amount=Decimal("20000.00"))

    assert updated.max_amount == Decimal("20000.00")
    assert updated.min_amount == Decimal("5.00")


def test_update_service_changes_both_amounts(db_session):
    service = _create(db_session)

    updated = CatalogService(db_session).update_service(
        service.id, min_amount=Decimal("200.00"), max_amount=Decimal("300.00")
    )

    assert updated.min_amount == Decimal("200.00")
    assert updated.max_amount == Decimal("300.00")


@pytest.mark.parametrize("min_amount", [Decimal("0.00"), Decimal("-0.01")])
def test_update_service_requires_a_positive_minimum(db_session, min_amount):
    service = _create(db_session)

    with pytest.raises(InvalidServiceAmountError):
        CatalogService(db_session).update_service(service.id, min_amount=min_amount)

    assert service.min_amount == Decimal("5.00")


def test_update_service_rejects_a_minimum_above_the_existing_maximum(db_session):
    service = _create(db_session)

    with pytest.raises(InvalidServiceAmountError):
        CatalogService(db_session).update_service(service.id, min_amount=Decimal("20000.00"))

    assert service.min_amount == Decimal("5.00")
    assert service.max_amount == Decimal("10000.00")


def test_update_service_rejects_a_maximum_below_the_existing_minimum(db_session):
    service = _create(db_session)

    with pytest.raises(InvalidServiceAmountError):
        CatalogService(db_session).update_service(service.id, max_amount=Decimal("1.00"))

    assert service.min_amount == Decimal("5.00")
    assert service.max_amount == Decimal("10000.00")


def test_update_service_rejects_supplied_amounts_in_the_wrong_order(db_session):
    service = _create(db_session)

    with pytest.raises(InvalidServiceAmountError):
        CatalogService(db_session).update_service(
            service.id, min_amount=Decimal("300.00"), max_amount=Decimal("200.00")
        )

    assert service.min_amount == Decimal("5.00")
    assert service.max_amount == Decimal("10000.00")


def test_update_service_rejects_amounts_with_more_than_two_decimal_places(db_session):
    service = _create(db_session)

    with pytest.raises(InvalidServiceAmountError):
        CatalogService(db_session).update_service(service.id, min_amount=Decimal("5.001"))

    with pytest.raises(InvalidServiceAmountError):
        CatalogService(db_session).update_service(service.id, max_amount=Decimal("10.999"))

    assert service.min_amount == Decimal("5.00")
    assert service.max_amount == Decimal("10000.00")


def test_update_service_accepts_amounts_with_trailing_zeros(db_session):
    service = _create(db_session)

    updated = CatalogService(db_session).update_service(
        service.id, min_amount=Decimal("5.000"), max_amount=Decimal("10.000")
    )

    assert updated.min_amount == Decimal("5.000")
    assert updated.max_amount == Decimal("10.000")


def test_update_service_rejects_amounts_exceeding_numeric_14_2(db_session):
    service = _create(db_session)

    with pytest.raises(InvalidServiceAmountError):
        CatalogService(db_session).update_service(
            service.id, max_amount=Decimal("1000000000000.00")
        )

    assert service.max_amount == Decimal("10000.00")


def test_update_service_preserves_omitted_values(db_session):
    service = _create(db_session, customer_sets_amount=True)

    updated = CatalogService(db_session).update_service(service.id, name="Postpaid electricity")

    assert updated.name == "Postpaid electricity"
    assert updated.identifier_field == "meter_number"
    assert updated.min_amount == Decimal("5.00")
    assert updated.max_amount == Decimal("10000.00")
    assert updated.customer_sets_amount is True


def test_update_service_can_clear_customer_sets_amount(db_session):
    service = _create(db_session, customer_sets_amount=True)

    updated = CatalogService(db_session).update_service(service.id, customer_sets_amount=False)

    assert updated.customer_sets_amount is False


def test_update_service_can_set_customer_sets_amount(db_session):
    service = _create(db_session)

    updated = CatalogService(db_session).update_service(service.id, customer_sets_amount=True)

    assert updated.customer_sets_amount is True


def test_update_service_requires_an_existing_service(db_session):
    with pytest.raises(catalog_errors.ServiceNotFoundError):
        CatalogService(db_session).update_service(uuid4(), name="Missing")


def test_update_service_does_not_accept_an_immutable_public_id(db_session):
    service = _create(db_session)

    with pytest.raises(TypeError):
        CatalogService(db_session).update_service(service.id, public_id="another-service")

    assert service.public_id == "electroco-prepaid"


def test_update_service_does_not_accept_an_immutable_biller_id(db_session):
    service = _create(db_session)
    original_biller_id = service.biller_id

    with pytest.raises(TypeError):
        CatalogService(db_session).update_service(service.id, biller_id=uuid4())

    assert service.biller_id == original_biller_id


def test_update_service_changes_updated_at(db_session):
    service = _create(db_session)
    old = _with_old_timestamp(db_session, service)

    CatalogService(db_session).update_service(service.id, name="Postpaid electricity")
    stored = _stored(db_session, service.id)

    assert stored.updated_at is not None
    assert stored.updated_at.replace(tzinfo=None) > old


def test_invalid_name_does_not_leave_the_identifier_field_modified(db_session):
    service = _create(db_session)

    with pytest.raises(InvalidServiceNameError):
        CatalogService(db_session).update_service(
            service.id, name="", identifier_field="account_number"
        )

    assert service.name == "Prepaid electricity"
    assert service.identifier_field == "meter_number"


def test_invalid_amount_does_not_leave_the_name_or_timestamp_modified(db_session):
    service = _create(db_session)
    old = _with_old_timestamp(db_session, service)

    with pytest.raises(InvalidServiceAmountError):
        CatalogService(db_session).update_service(
            service.id, name="Postpaid electricity", min_amount=Decimal("5.001")
        )

    assert service.name == "Prepaid electricity"
    assert service.min_amount == Decimal("5.00")
    assert service.updated_at == old


def test_invalid_combined_amounts_do_not_leave_the_name_modified(db_session):
    service = _create(db_session)
    old = _with_old_timestamp(db_session, service)

    with pytest.raises(InvalidServiceAmountError):
        CatalogService(db_session).update_service(
            service.id, name="Postpaid electricity", min_amount=Decimal("20000.00")
        )

    assert service.name == "Prepaid electricity"
    assert service.min_amount == Decimal("5.00")
    assert service.max_amount == Decimal("10000.00")
    assert service.updated_at == old


def test_update_service_does_not_commit(db_session):
    service = _create(db_session)

    CatalogService(db_session).update_service(service.id, name="Postpaid electricity")
    db_session.rollback()

    assert _service_count(db_session) == 0


def test_service_not_found_shares_the_catalog_base():
    assert issubclass(catalog_errors.ServiceNotFoundError, CatalogError)
