"""Regression tests for the service identifier-field invariant (D1).

An active service is publicly visible and payable only when a required input-field
definition matches the service's configured identifier field.
"""

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.biller_catalog.errors import (
    InvalidServiceIdentifierFieldError,
    MissingInputFieldError,
)
from app.biller_catalog.models import (
    Biller,
    BillerCategory,
    BillerService,
    ServiceInputField,
)
from app.biller_catalog.service import CatalogService

from ._api_helpers import (
    auth_headers,
    field_payload,
    login,
    seed_biller,
    seed_catalog,
    service_payload,
)


def _biller(session) -> Biller:
    return CatalogService(session).create_biller(
        code="ELECTROCO",
        name="ElectroCo",
        category=BillerCategory.ELECTRICITY,
    )


def _service(session, biller: Biller, **overrides) -> BillerService:
    values = {
        "public_id": "electroco-prepaid",
        "name": "Prepaid electricity",
        "identifier_field": "meter_number",
        "min_amount": Decimal("5.00"),
        "max_amount": Decimal("10000.00"),
    }
    values.update(overrides)
    return CatalogService(session).create_service(biller.id, **values)


def _field(
    session,
    service: BillerService,
    *,
    name: str = "meter_number",
    label: str = "Meter number",
    display_order: int = 1,
    is_required: bool = True,
) -> ServiceInputField:
    return CatalogService(session).add_input_field(
        service.id,
        name=name,
        label=label,
        display_order=display_order,
        is_required=is_required,
    )


def _list(session):
    return CatalogService(session).list_active_billers()


def _resolve(session, public_id: str = "electroco-prepaid", **fields):
    return CatalogService(session).resolve_service(public_id, fields)


def _admin_headers(auth) -> dict[str, str]:
    return auth_headers(login(auth, role="admin"))


def _field_count(session) -> int:
    return session.scalar(select(func.count()).select_from(ServiceInputField))


# --- Creation workflow ----------------------------------------------------


def test_service_without_identifier_definition_is_hidden_from_the_public_catalog(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)

    assert service.id is not None
    assert service.active is True

    views = _list(db_session)

    assert tuple(view.code for view in views) == ("ELECTROCO",)
    assert views[0].services == ()


def test_resolve_service_rejects_a_missing_identifier_definition(db_session):
    biller = _biller(db_session)
    _service(db_session, biller)

    with pytest.raises(InvalidServiceIdentifierFieldError):
        _resolve(db_session, meter_number="12345")


def test_adding_the_required_identifier_field_makes_the_service_public_and_resolvable(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)

    assert _list(db_session)[0].services == ()

    _field(db_session, service, name="meter_number", is_required=True)

    views = _list(db_session)
    service_view = views[0].services[0]

    assert getattr(service_view, "identifier_field", None) == "meter_number"
    assert [
        (field_view.name, field_view.is_required) for field_view in service_view.input_fields
    ] == [("meter_number", True)]

    resolved = _resolve(db_session, meter_number=" 12345 ")
    assert resolved.customer_identifier == "12345"


# --- Mutation guards ------------------------------------------------------


def test_removing_the_identifier_definition_is_rejected(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)
    field = _field(db_session, service)

    with pytest.raises(InvalidServiceIdentifierFieldError):
        CatalogService(db_session).remove_input_field(field.id)

    db_session.expire_all()
    assert db_session.get(ServiceInputField, field.id) is not None
    assert _list(db_session)[0].services[0].identifier_field == "meter_number"


def test_renaming_the_identifier_definition_is_rejected(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)
    field = _field(db_session, service)

    with pytest.raises(InvalidServiceIdentifierFieldError):
        CatalogService(db_session).update_input_field(field.id, name="account_number")

    db_session.expire_all()
    stored = db_session.get(ServiceInputField, field.id)
    assert stored is not None
    assert stored.name == "meter_number"
    assert _list(db_session)[0].services[0].identifier_field == "meter_number"


def test_identifier_definition_cannot_be_added_as_optional(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)

    with pytest.raises(InvalidServiceIdentifierFieldError):
        _field(db_session, service, name="meter_number", is_required=False)

    assert _field_count(db_session) == 0
    assert _list(db_session)[0].services == ()


def test_identifier_definition_cannot_be_made_optional(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)
    field = _field(db_session, service)

    with pytest.raises(InvalidServiceIdentifierFieldError):
        CatalogService(db_session).update_input_field(field.id, is_required=False)

    db_session.expire_all()
    stored = db_session.get(ServiceInputField, field.id)
    assert stored is not None
    assert stored.is_required is True
    assert _list(db_session)[0].services[0].input_fields[0].is_required is True


# --- Changing the service identifier -------------------------------------


def test_changing_identifier_field_requires_an_existing_target_definition(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)
    _field(db_session, service)

    with pytest.raises(InvalidServiceIdentifierFieldError):
        CatalogService(db_session).update_service(service.id, identifier_field="account_number")

    db_session.expire_all()
    stored = db_session.get(BillerService, service.id)
    assert stored is not None
    assert stored.identifier_field == "meter_number"


def test_changing_identifier_field_rejects_an_optional_target_and_accepts_a_required_one(
    db_session,
):
    biller = _biller(db_session)
    service = _service(db_session, biller)
    _field(db_session, service, name="meter_number", display_order=1)
    account = _field(
        db_session,
        service,
        name="account_number",
        label="Account number",
        display_order=2,
        is_required=False,
    )

    with pytest.raises(InvalidServiceIdentifierFieldError):
        CatalogService(db_session).update_service(service.id, identifier_field="account_number")

    db_session.expire_all()
    assert db_session.get(BillerService, service.id).identifier_field == "meter_number"

    CatalogService(db_session).update_input_field(account.id, is_required=True)
    updated = CatalogService(db_session).update_service(
        service.id, identifier_field="account_number"
    )
    assert updated.identifier_field == "account_number"

    service_view = _list(db_session)[0].services[0]
    assert service_view.identifier_field == "account_number"
    assert [
        (field_view.name, field_view.is_required) for field_view in service_view.input_fields
    ] == [("meter_number", True), ("account_number", True)]

    with pytest.raises(MissingInputFieldError):
        _resolve(db_session, account_number="A-1")

    resolved = _resolve(db_session, meter_number="M-1", account_number=" A-1 ")
    assert resolved.identifier_field == "account_number"
    assert resolved.customer_identifier == "A-1"


# --- Legacy / corrupted configuration ------------------------------------


def test_public_catalog_hides_a_service_with_an_optional_identifier_definition(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)
    field = _field(db_session, service)

    field.is_required = False
    db_session.flush()

    assert _list(db_session)[0].services == ()


def test_resolve_service_rejects_an_optional_identifier_definition(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)
    field = _field(db_session, service)

    field.is_required = False
    db_session.flush()

    with pytest.raises(InvalidServiceIdentifierFieldError):
        _resolve(db_session, meter_number="12345")


def test_public_catalog_and_resolution_agree_on_the_required_identifier_contract(db_session):
    biller = _biller(db_session)
    service = _service(db_session, biller)
    _field(db_session, service, name="meter_number", display_order=1)
    _field(
        db_session,
        service,
        name="nickname",
        label="Nickname",
        display_order=2,
        is_required=False,
    )

    service_view = _list(db_session)[0].services[0]
    advertised = {
        field_view.name: field_view.is_required for field_view in service_view.input_fields
    }

    assert service_view.identifier_field == "meter_number"
    assert advertised["meter_number"] is True

    with pytest.raises(MissingInputFieldError):
        _resolve(db_session)

    resolved = _resolve(db_session, meter_number="12345")
    assert resolved.customer_identifier == "12345"
    assert set(resolved.fields) == {"meter_number"}


# --- Public HTTP API ------------------------------------------------------


def test_public_api_hides_service_until_required_identifier_field_is_configured(api_env):
    client, testing_session, auth = api_env
    headers = _admin_headers(auth)
    with testing_session() as session:
        seed_biller(session)
        session.commit()

    created = client.post(
        "/catalog/billers/ELECTROCO/services",
        json=service_payload(),
        headers=headers,
    )
    assert created.status_code == 201

    assert client.get("/catalog/billers").json()[0]["services"] == []

    added = client.post(
        "/catalog/services/electroco-prepaid/fields",
        json=field_payload(),
        headers=headers,
    )
    assert added.status_code == 201

    services = client.get("/catalog/billers").json()[0]["services"]
    assert len(services) == 1
    assert services[0].get("identifier_field") == "meter_number"
    assert [(field["name"], field["is_required"]) for field in services[0]["input_fields"]] == [
        ("meter_number", True)
    ]


def test_public_api_exposes_identifier_field_for_the_seeded_catalog(api_env):
    client, testing_session, _ = api_env
    with testing_session() as session:
        seed_catalog(session)

    services = client.get("/catalog/billers").json()[0]["services"]

    assert len(services) == 1
    assert services[0].get("identifier_field") == "meter_number"
    assert services[0]["input_fields"][0]["name"] == "meter_number"
    assert services[0]["input_fields"][0]["is_required"] is True


def test_write_api_rejects_deleting_the_identifier_field(api_env):
    client, testing_session, auth = api_env
    headers = _admin_headers(auth)
    with testing_session() as session:
        seeded = seed_catalog(session)
    field_id = seeded["field_id"]

    response = client.delete(f"/catalog/input-fields/{field_id}", headers=headers)

    assert response.status_code == 422
    with testing_session() as session:
        assert session.get(ServiceInputField, field_id) is not None
    services = client.get("/catalog/billers").json()[0]["services"]
    assert services[0]["identifier_field"] == "meter_number"
    assert [field["name"] for field in services[0]["input_fields"]] == ["meter_number"]


def test_write_api_rejects_making_the_identifier_field_optional(api_env):
    client, testing_session, auth = api_env
    headers = _admin_headers(auth)
    with testing_session() as session:
        seeded = seed_catalog(session)
    field_id = seeded["field_id"]

    response = client.patch(
        f"/catalog/input-fields/{field_id}",
        json={"is_required": False},
        headers=headers,
    )

    assert response.status_code == 422
    with testing_session() as session:
        field = session.get(ServiceInputField, field_id)
        assert field is not None
        assert field.is_required is True


def test_write_api_rejects_changing_identifier_field_without_a_required_target(api_env):
    client, testing_session, auth = api_env
    headers = _admin_headers(auth)
    with testing_session() as session:
        seed_catalog(session)

    response = client.patch(
        "/catalog/services/electroco-prepaid",
        json={"identifier_field": "account_number"},
        headers=headers,
    )

    assert response.status_code == 422
    with testing_session() as session:
        stored = session.scalar(
            select(BillerService).where(BillerService.public_id == "electroco-prepaid")
        )
        assert stored is not None
        assert stored.identifier_field == "meter_number"


def test_write_api_allows_changing_identifier_field_to_a_required_configured_field(api_env):
    client, testing_session, auth = api_env
    headers = _admin_headers(auth)
    with testing_session() as session:
        seed_catalog(session)

    added = client.post(
        "/catalog/services/electroco-prepaid/fields",
        json=field_payload(
            name="account_number",
            label="Account number",
            display_order=2,
        ),
        headers=headers,
    )
    assert added.status_code == 201

    response = client.patch(
        "/catalog/services/electroco-prepaid",
        json={"identifier_field": "account_number"},
        headers=headers,
    )
    assert response.status_code == 200

    services = client.get("/catalog/billers").json()[0]["services"]
    assert services[0].get("identifier_field") == "account_number"
    assert [(field["name"], field["is_required"]) for field in services[0]["input_fields"]] == [
        ("meter_number", True),
        ("account_number", True),
    ]
