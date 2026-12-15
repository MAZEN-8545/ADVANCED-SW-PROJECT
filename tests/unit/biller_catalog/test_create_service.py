"""Service tests for creating biller services (US-08)."""

from decimal import Decimal, localcontext
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.biller_catalog.errors import (
    BillerNotFoundError,
    CatalogError,
    InvalidServiceAmountError,
    InvalidServiceIdentifierFieldError,
    InvalidServiceNameError,
    InvalidServicePublicIdError,
    ServicePublicIdAlreadyExistsError,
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


def _service_count(session) -> int:
    return session.scalar(select(func.count()).select_from(BillerService))


def test_create_service_persists_an_active_service(db_session):
    biller = _biller(db_session)

    service = _create(
        db_session, biller, min_amount=Decimal("5.01"), max_amount=Decimal("10000.01")
    )

    assert service.id is not None
    assert service.biller_id == biller.id
    assert service.public_id == "electroco-prepaid"
    assert service.name == "Prepaid electricity"
    assert service.identifier_field == "meter_number"
    assert service.customer_sets_amount is False
    assert service.min_amount == Decimal("5.01")
    assert service.max_amount == Decimal("10000.01")
    assert service.active is True
    assert _service_count(db_session) == 1


def test_create_service_strips_public_id_whitespace(db_session):
    service = _create(db_session, public_id="  electroco-prepaid  ")
    db_session.expire_all()

    assert db_session.get(BillerService, service.id).public_id == "electroco-prepaid"


def test_create_service_accepts_a_public_id_at_the_length_limit(db_session):
    public_id = "p" * 64

    assert _create(db_session, public_id=public_id).public_id == public_id


@pytest.mark.parametrize("public_id", ["", "   ", "p" * 65])
def test_create_service_rejects_invalid_public_ids(db_session, public_id):
    with pytest.raises(InvalidServicePublicIdError):
        _create(db_session, public_id=public_id)

    assert _service_count(db_session) == 0


def test_create_service_strips_name_whitespace(db_session):
    service = _create(db_session, name="  Prepaid electricity  ")
    db_session.expire_all()

    assert db_session.get(BillerService, service.id).name == "Prepaid electricity"


def test_create_service_accepts_a_name_at_the_length_limit(db_session):
    name = "N" * 120

    assert _create(db_session, name=name).name == name


@pytest.mark.parametrize("name", ["", "   ", "N" * 121])
def test_create_service_rejects_invalid_names(db_session, name):
    with pytest.raises(InvalidServiceNameError):
        _create(db_session, name=name)

    assert _service_count(db_session) == 0


def test_create_service_strips_identifier_field_whitespace(db_session):
    service = _create(db_session, identifier_field="  meter_number  ")
    db_session.expire_all()

    assert db_session.get(BillerService, service.id).identifier_field == "meter_number"


def test_create_service_accepts_an_identifier_field_at_the_length_limit(db_session):
    identifier_field = "i" * 64

    assert (
        _create(db_session, identifier_field=identifier_field).identifier_field == identifier_field
    )


@pytest.mark.parametrize("identifier_field", ["", "   ", "i" * 65])
def test_create_service_rejects_invalid_identifier_fields(db_session, identifier_field):
    with pytest.raises(InvalidServiceIdentifierFieldError):
        _create(db_session, identifier_field=identifier_field)

    assert _service_count(db_session) == 0


def test_create_service_records_a_customer_priced_service(db_session):
    service = _create(db_session, customer_sets_amount=True)

    assert service.customer_sets_amount is True


@pytest.mark.parametrize("min_amount", [Decimal("0.00"), Decimal("-0.01")])
def test_minimum_amount_must_be_positive(db_session, min_amount):
    with pytest.raises(InvalidServiceAmountError):
        _create(db_session, min_amount=min_amount)

    assert _service_count(db_session) == 0


def test_maximum_amount_cannot_be_below_the_minimum(db_session):
    with pytest.raises(InvalidServiceAmountError):
        _create(db_session, min_amount=Decimal("100.00"), max_amount=Decimal("99.99"))

    assert _service_count(db_session) == 0


def test_maximum_amount_may_equal_the_minimum(db_session):
    service = _create(db_session, min_amount=Decimal("50.00"), max_amount=Decimal("50.00"))

    assert service.max_amount == service.min_amount


def test_minimum_amount_with_more_than_two_decimal_places_is_rejected(db_session):
    with pytest.raises(InvalidServiceAmountError):
        _create(db_session, min_amount=Decimal("5.001"))

    assert _service_count(db_session) == 0


def test_maximum_amount_with_more_than_two_decimal_places_is_rejected(db_session):
    with pytest.raises(InvalidServiceAmountError):
        _create(db_session, min_amount=Decimal("5.00"), max_amount=Decimal("10.999"))

    assert _service_count(db_session) == 0


def test_amounts_with_trailing_zeros_are_accepted(db_session):
    service = _create(db_session, min_amount=Decimal("5.000"), max_amount=Decimal("10.000"))

    assert service.min_amount == Decimal("5.000")
    assert service.max_amount == Decimal("10.000")


def test_two_decimal_amounts_are_accepted(db_session):
    service = _create(db_session, min_amount=Decimal("5.01"), max_amount=Decimal("10.99"))

    assert service.min_amount == Decimal("5.01")
    assert service.max_amount == Decimal("10.99")


def test_maximum_amount_exceeding_numeric_14_2_is_rejected(db_session):
    with pytest.raises(InvalidServiceAmountError):
        _create(db_session, max_amount=Decimal("1000000000000.00"))

    assert _service_count(db_session) == 0


def test_extremely_high_fractional_precision_is_rejected(db_session):
    amount = Decimal("0." + "1" * 100)

    with pytest.raises(InvalidServiceAmountError):
        _create(db_session, min_amount=amount)

    assert _service_count(db_session) == 0


def test_quantize_failure_is_translated_to_a_catalog_error(db_session):
    with localcontext() as context:
        context.prec = 2

        with pytest.raises(InvalidServiceAmountError):
            _create(db_session, min_amount=Decimal("5.00"), max_amount=Decimal("10.00"))

    assert _service_count(db_session) == 0


def test_largest_numeric_14_2_amount_is_accepted(db_session):
    max_amount = Decimal("999999999999.99")

    service = _create(db_session, max_amount=max_amount)

    assert service.max_amount == max_amount


@pytest.mark.parametrize(
    "amount",
    [Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")],
)
def test_non_finite_amounts_are_rejected(db_session, amount):
    with pytest.raises(InvalidServiceAmountError):
        _create(db_session, min_amount=amount)

    assert _service_count(db_session) == 0


def test_create_service_requires_an_existing_biller(db_session):
    with pytest.raises(BillerNotFoundError):
        CatalogService(db_session).create_service(
            uuid4(),
            public_id="orphan",
            name="Orphan service",
            identifier_field="account_number",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("100.00"),
        )

    assert _service_count(db_session) == 0


def test_create_service_rejects_a_duplicate_public_id(db_session):
    biller = _biller(db_session)
    _create(db_session, biller)

    with pytest.raises(ServicePublicIdAlreadyExistsError):
        _create(db_session, biller, name="Duplicate")

    assert _service_count(db_session) == 1


def test_stripped_public_ids_are_treated_as_duplicates(db_session):
    biller = _biller(db_session)
    _create(db_session, biller, public_id="electroco-prepaid")

    with pytest.raises(ServicePublicIdAlreadyExistsError):
        _create(db_session, biller, public_id="  electroco-prepaid  ")

    assert _service_count(db_session) == 1


def test_public_id_is_unique_across_billers(db_session):
    first = _biller(db_session)
    _create(db_session, first)
    second = CatalogService(db_session).create_biller(
        code="AQUACO", name="AquaCo", category=BillerCategory.WATER
    )

    with pytest.raises(ServicePublicIdAlreadyExistsError):
        _create(db_session, second)

    assert _service_count(db_session) == 1


def test_concurrent_duplicate_is_translated_and_session_stays_usable(db_session, monkeypatch):
    biller = _biller(db_session)
    service = CatalogService(db_session)
    _create(db_session, biller, public_id="electroco-prepaid")

    original = CatalogService._service_id_for_public_id
    checks = 0

    def miss_the_existing_row_once(self, public_id):
        nonlocal checks
        checks += 1
        return None if checks == 1 else original(self, public_id)

    monkeypatch.setattr(CatalogService, "_service_id_for_public_id", miss_the_existing_row_once)

    with pytest.raises(ServicePublicIdAlreadyExistsError):
        service.create_service(
            biller.id,
            public_id="electroco-prepaid",
            name="Duplicate",
            identifier_field="meter_number",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("100.00"),
        )

    assert checks == 2
    assert _service_count(db_session) == 1

    postpaid = service.create_service(
        biller.id,
        public_id="electroco-postpaid",
        name="Postpaid electricity",
        identifier_field="meter_number",
        min_amount=Decimal("5.00"),
        max_amount=Decimal("10000.00"),
    )

    assert postpaid.id is not None


def test_create_service_does_not_commit(db_session):
    _create(db_session)

    db_session.rollback()

    assert _service_count(db_session) == 0


@pytest.mark.parametrize(
    "error_type",
    [
        InvalidServicePublicIdError,
        InvalidServiceNameError,
        InvalidServiceIdentifierFieldError,
        InvalidServiceAmountError,
        ServicePublicIdAlreadyExistsError,
    ],
)
def test_service_errors_share_the_catalog_base(error_type):
    assert issubclass(error_type, CatalogError)
