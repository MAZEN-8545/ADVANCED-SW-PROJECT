"""Service tests for listing active billers (US-10)."""

from decimal import Decimal

from sqlalchemy import event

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


def _list(session):
    return CatalogService(session).list_active_billers()


def test_empty_catalog_returns_an_empty_tuple(db_session):
    assert _list(db_session) == ()


def test_inactive_billers_are_excluded(db_session):
    _biller(db_session, code="AQUACO", name="AquaCo", category=BillerCategory.WATER)
    inactive = _biller(
        db_session,
        code="ELECTROCO",
        name="ElectroCo",
        category=BillerCategory.ELECTRICITY,
        active=False,
    )
    _service(db_session, inactive)

    result = _list(db_session)

    assert tuple(biller.code for biller in result) == ("AQUACO",)


def test_inactive_services_are_excluded(db_session):
    biller = _biller(db_session)
    inactive = _service(db_session, biller, public_id="electroco-prepaid", active=False)
    active = _service(
        db_session, biller, public_id="electroco-postpaid", name="Postpaid electricity"
    )
    _field(db_session, inactive)
    _field(db_session, active)

    result = _list(db_session)

    assert tuple(service.public_id for service in result[0].services) == ("electroco-postpaid",)


def test_active_biller_without_active_services_is_included(db_session):
    _biller(db_session)

    result = _list(db_session)

    assert len(result) == 1
    assert result[0].services == ()


def test_list_returns_frozen_dtos_instead_of_orm_objects(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)
    _field(db_session, service)

    result = _list(db_session)
    biller_view = result[0]
    service_view = biller_view.services[0]
    field_view = service_view.input_fields[0]

    assert isinstance(result, tuple)
    assert type(biller_view).__module__ == "app.biller_catalog.service"
    assert type(biller_view).__name__ == "BillerView"
    assert type(service_view).__name__ == "ServiceView"
    assert type(field_view).__name__ == "InputFieldView"
    assert not isinstance(biller_view, Biller)


def test_list_includes_biller_and_service_configuration(db_session):
    biller = _biller(
        db_session,
        code="ELECTROCO",
        name="ElectroCo",
        category=BillerCategory.ELECTRICITY,
    )
    service = _service(
        db_session,
        biller,
        public_id="electroco-prepaid",
        name="Prepaid electricity",
        customer_sets_amount=True,
    )
    _field(
        db_session,
        service,
        name="meter_number",
        label="Meter number",
        display_order=1,
        is_required=True,
    )

    result = _list(db_session)
    biller_view = result[0]
    service_view = biller_view.services[0]

    assert biller_view.code == "ELECTROCO"
    assert biller_view.name == "ElectroCo"
    assert biller_view.category is BillerCategory.ELECTRICITY
    assert service_view.public_id == "electroco-prepaid"
    assert service_view.name == "Prepaid electricity"
    assert service_view.min_amount == Decimal("5.00")
    assert service_view.max_amount == Decimal("10000.00")
    assert service_view.customer_sets_amount is True
    assert service_view.input_fields[0].name == "meter_number"
    assert service_view.input_fields[0].label == "Meter number"
    assert service_view.input_fields[0].display_order == 1
    assert service_view.input_fields[0].is_required is True


def test_list_includes_configured_validation_patterns(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)
    field = _field(db_session, service)
    field.validation_pattern = "^[0-9]{6}$"
    db_session.flush()

    view = _list(db_session)[0].services[0].input_fields[0]

    assert view.validation_pattern == "^[0-9]{6}$"


def test_list_returns_none_for_absent_validation_patterns(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)
    _field(db_session, service)

    view = _list(db_session)[0].services[0].input_fields[0]

    assert view.validation_pattern is None


def test_billers_are_ordered_by_code(db_session):
    _biller(db_session, code="TOPUPNET", name="TopUpNet", category=BillerCategory.MOBILE)
    _biller(db_session, code="ELECTROCO", name="ElectroCo")
    _biller(db_session, code="AQUACO", name="AquaCo", category=BillerCategory.WATER)

    result = _list(db_session)

    assert tuple(biller.code for biller in result) == ("AQUACO", "ELECTROCO", "TOPUPNET")


def test_services_are_ordered_by_public_id(db_session):
    biller = _biller(db_session)
    postpaid = _service(
        db_session, biller, public_id="electroco-postpaid", name="Postpaid electricity"
    )
    prepaid = _service(
        db_session, biller, public_id="electroco-prepaid", name="Prepaid electricity"
    )
    _field(db_session, postpaid)
    _field(db_session, prepaid)

    result = _list(db_session)

    assert tuple(service.public_id for service in result[0].services) == (
        "electroco-postpaid",
        "electroco-prepaid",
    )


def test_input_fields_are_ordered_by_display_order_then_name(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller, identifier_field="alpha")
    _field(db_session, service, name="zeta", label="Zeta", display_order=5)
    _field(db_session, service, name="beta", label="Beta", display_order=5)
    _field(db_session, service, name="alpha", label="Alpha", display_order=1)

    result = _list(db_session)

    assert tuple(field.name for field in result[0].services[0].input_fields) == (
        "alpha",
        "beta",
        "zeta",
    )


def test_each_service_lists_only_its_own_fields(db_session):
    biller = _biller(db_session)
    first = _service(db_session, biller, public_id="electroco-prepaid")
    second = _service(
        db_session,
        biller,
        public_id="electroco-postpaid",
        name="Postpaid electricity",
        identifier_field="account_number",
    )
    _field(db_session, first, name="meter_number", display_order=1)
    _field(db_session, second, name="account_number", display_order=1)

    result = _list(db_session)

    services = {service.public_id: service for service in result[0].services}
    assert tuple(field.name for field in services["electroco-prepaid"].input_fields) == (
        "meter_number",
    )
    assert tuple(field.name for field in services["electroco-postpaid"].input_fields) == (
        "account_number",
    )


def test_service_without_fields_is_hidden_from_the_catalog(db_session):
    biller = _biller(db_session)
    _service(db_session, biller)

    result = _list(db_session)

    assert result[0].services == ()


def test_listing_does_not_mutate_the_session(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)
    _field(db_session, service)
    db_session.flush()

    new_before = set(db_session.new)
    dirty_before = set(db_session.dirty)
    deleted_before = set(db_session.deleted)

    _list(db_session)

    assert set(db_session.new) == new_before
    assert set(db_session.dirty) == dirty_before
    assert set(db_session.deleted) == deleted_before


def test_listing_uses_a_constant_number_of_queries(db_session):
    for code, category in (
        ("AQUACO", BillerCategory.WATER),
        ("ELECTROCO", BillerCategory.ELECTRICITY),
    ):
        biller = _biller(db_session, code=code, name=code.title(), category=category)
        first = _service(db_session, biller, public_id=f"{code.lower()}-one")
        second = _service(db_session, biller, public_id=f"{code.lower()}-two")
        _field(db_session, first)
        _field(db_session, second, name="account_number", label="Account number")
    db_session.flush()

    statements = []

    def _record(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", _record)
    try:
        _list(db_session)
    finally:
        event.remove(engine, "before_cursor_execute", _record)

    assert len(statements) <= 2
