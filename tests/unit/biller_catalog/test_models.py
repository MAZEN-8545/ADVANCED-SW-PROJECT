"""Persistence and constraint tests for the Biller Catalog foundation (US-08, US-10).

Only the three Catalog tables are exercised here: `billers`, `biller_services` and
`service_input_fields`. Service-layer behaviour and the `CatalogPort` adapter are
covered by later TDD slices.
"""

from decimal import Decimal

import pytest
from sqlalchemy import Numeric, func, insert, select
from sqlalchemy.exc import IntegrityError

from app.biller_catalog.models import (
    Biller,
    BillerCategory,
    BillerService,
    IntegrationStyle,
    ServiceInputField,
)


def _biller(code: str = "ELECTROCO", **overrides) -> Biller:
    values = {
        "code": code,
        "name": "ElectroCo",
        "category": BillerCategory.ELECTRICITY,
        "integration_style": IntegrationStyle.REST_SYNC,
    }
    values.update(overrides)
    return Biller(**values)


def _service(biller: Biller, public_id: str = "electroco-prepaid", **overrides) -> BillerService:
    values = {
        "biller_id": biller.id,
        "public_id": public_id,
        "name": "Prepaid electricity",
        "identifier_field": "meter_number",
        "min_amount": Decimal("5.00"),
        "max_amount": Decimal("10000.00"),
    }
    values.update(overrides)
    return BillerService(**values)


def _field(service: BillerService, name: str = "meter_number", **overrides) -> ServiceInputField:
    values = {
        "service_id": service.id,
        "name": name,
        "label": name.replace("_", " ").title(),
        "display_order": 1,
    }
    values.update(overrides)
    return ServiceInputField(**values)


def _biller_with_service(
    db_session, code: str = "ELECTROCO", public_id: str = "electroco-prepaid", **overrides
):
    biller = _biller(code)
    db_session.add(biller)
    db_session.flush()
    service = _service(biller, public_id, **overrides)
    db_session.add(service)
    db_session.flush()
    return biller, service


def test_one_biller_can_have_multiple_services(db_session):
    biller = _biller()
    db_session.add(biller)
    db_session.flush()
    db_session.add_all(
        [
            _service(biller, public_id="electroco-prepaid", name="Prepaid meter"),
            _service(biller, public_id="electroco-postpaid", name="Postpaid meter"),
        ]
    )
    db_session.flush()

    count = db_session.scalar(
        select(func.count()).select_from(BillerService).where(BillerService.biller_id == biller.id)
    )

    assert count == 2


def test_service_belongs_to_one_biller(db_session):
    biller, service = _biller_with_service(db_session)
    db_session.expire_all()

    stored = db_session.get(BillerService, service.id)

    assert stored is not None
    assert stored.biller_id == biller.id
    assert db_session.get(Biller, biller.id).category is BillerCategory.ELECTRICITY
    (foreign_key,) = BillerService.__table__.c.biller_id.foreign_keys
    assert foreign_key.target_fullname == "billers.id"


def test_service_can_have_multiple_input_fields(db_session):
    _, service = _biller_with_service(db_session)
    db_session.add_all(
        [
            _field(service, "meter_number", label="Meter number", display_order=1),
            _field(service, "nickname", label="Nickname", display_order=2),
        ]
    )
    db_session.flush()

    names = db_session.scalars(
        select(ServiceInputField.name).where(ServiceInputField.service_id == service.id)
    ).all()

    assert set(names) == {"meter_number", "nickname"}


def test_public_service_id_is_unique_across_billers(db_session):
    _biller_with_service(db_session, code="ELECTROCO", public_id="shared-service")
    second_biller = _biller("AQUACO")
    db_session.add(second_biller)
    db_session.flush()
    db_session.add(_service(second_biller, public_id="shared-service", name="Duplicate"))

    with pytest.raises(IntegrityError):
        db_session.flush()


@pytest.mark.parametrize("amount", [Decimal("0.00"), Decimal("-0.01")])
def test_minimum_amount_must_be_positive(db_session, amount):
    biller = _biller()
    db_session.add(biller)
    db_session.flush()
    db_session.add(_service(biller, min_amount=amount, max_amount=Decimal("100.00")))

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_maximum_amount_cannot_be_below_minimum(db_session):
    biller = _biller()
    db_session.add(biller)
    db_session.flush()
    db_session.add(_service(biller, min_amount=Decimal("100.00"), max_amount=Decimal("99.99")))

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_maximum_amount_may_equal_minimum(db_session):
    _, service = _biller_with_service(
        db_session, min_amount=Decimal("50.00"), max_amount=Decimal("50.00")
    )

    assert service.min_amount == Decimal("50.00")
    assert service.max_amount == Decimal("50.00")


def test_field_names_are_unique_within_a_service(db_session):
    _, service = _biller_with_service(db_session)
    db_session.add(_field(service, "meter_number", display_order=1))
    db_session.flush()
    db_session.add(_field(service, "meter_number", label="Meter again", display_order=2))

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_same_field_name_is_allowed_on_a_different_service(db_session):
    biller, electricity = _biller_with_service(db_session, public_id="electroco-prepaid")
    water = _service(
        biller, public_id="aquaco-water", name="Water", identifier_field="meter_number"
    )
    db_session.add(water)
    db_session.flush()
    db_session.add_all([_field(electricity), _field(water)])
    db_session.flush()

    assert db_session.scalar(select(func.count()).select_from(ServiceInputField)) == 2


def test_input_fields_keep_their_display_order(db_session):
    _, service = _biller_with_service(db_session)
    db_session.add_all(
        [
            _field(service, "phone_number", label="Phone number", display_order=2),
            _field(service, "meter_number", label="Meter number", display_order=1),
        ]
    )
    db_session.flush()

    ordered = db_session.scalars(
        select(ServiceInputField.name)
        .where(ServiceInputField.service_id == service.id)
        .order_by(ServiceInputField.display_order)
    ).all()

    assert ordered == ["meter_number", "phone_number"]


def test_display_order_cannot_be_negative(db_session):
    _, service = _biller_with_service(db_session)
    db_session.add(_field(service, display_order=-1))

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_input_fields_are_required_by_default(db_session):
    _, service = _biller_with_service(db_session)
    db_session.add(_field(service))
    db_session.flush()
    db_session.expire_all()

    stored = db_session.scalars(select(ServiceInputField)).one()

    assert stored.is_required is True


def test_database_marks_input_fields_required_by_default(db_session):
    _, service = _biller_with_service(db_session)
    db_session.execute(
        insert(ServiceInputField.__table__).values(
            service_id=service.id,
            name="meter_number",
            label="Meter number",
            display_order=0,
        )
    )

    assert db_session.scalar(select(ServiceInputField.is_required)) is True


def test_input_field_can_be_optional(db_session):
    _, service = _biller_with_service(db_session)
    db_session.add(_field(service, is_required=False))
    db_session.flush()
    db_session.expire_all()

    stored = db_session.scalars(select(ServiceInputField)).one()

    assert stored.is_required is False


def test_soft_disable_keeps_biller_and_service_records(db_session):
    biller, service = _biller_with_service(db_session)
    db_session.add(_field(service))
    db_session.flush()

    assert biller.active is True
    assert service.active is True

    biller.active = False
    service.active = False
    db_session.flush()
    db_session.expire_all()

    assert db_session.scalar(select(func.count()).select_from(Biller)) == 1
    assert db_session.scalar(select(func.count()).select_from(BillerService)) == 1
    assert db_session.scalar(select(func.count()).select_from(ServiceInputField)) == 1
    assert db_session.get(Biller, biller.id).active is False
    assert db_session.get(BillerService, service.id).active is False


def test_money_is_stored_as_decimal_numeric(db_session):
    _, service = _biller_with_service(
        db_session, min_amount=Decimal("5.50"), max_amount=Decimal("1234.56")
    )
    db_session.expire_all()

    stored = db_session.get(BillerService, service.id)

    assert stored is not None
    assert isinstance(stored.min_amount, Decimal)
    assert stored.min_amount == Decimal("5.50")
    assert stored.max_amount == Decimal("1234.56")
    column_type = BillerService.__table__.c.max_amount.type
    assert isinstance(column_type, Numeric)
    assert (column_type.precision, column_type.scale) == (14, 2)


def test_biller_code_is_unique(db_session):
    db_session.add(_biller("ELECTROCO"))
    db_session.flush()
    db_session.add(_biller("ELECTROCO", name="Duplicate"))

    with pytest.raises(IntegrityError):
        db_session.flush()


def test_biller_can_be_saved_without_an_integration_style(db_session):
    biller = Biller(code="TOPUPNET", name="TopUpNet", category=BillerCategory.MOBILE)
    db_session.add(biller)
    db_session.flush()
    db_session.expire_all()

    stored = db_session.get(Biller, biller.id)

    assert stored is not None
    assert stored.integration_style is None
    assert Biller.__table__.c.integration_style.nullable is True


def test_customer_sets_amount_defaults_to_biller_priced(db_session):
    _, service = _biller_with_service(db_session)

    assert service.customer_sets_amount is False


def test_customer_priced_service_uses_its_own_identifier_and_amount(db_session):
    _, service = _biller_with_service(
        db_session,
        public_id="topupnet-mobile",
        identifier_field="phone_number",
        customer_sets_amount=True,
    )

    assert service.customer_sets_amount is True
    assert service.identifier_field == "phone_number"
