"""PATCH semantics: explicit nulls and no-op updates (US-08 / US-09)."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.biller_catalog.models import (
    Biller,
    BillerCategory,
    BillerService,
    IntegrationStyle,
    ServiceInputField,
)
from app.shared.audit import AuditEntry

from ._api_helpers import auth_headers, login, seed_catalog

OLD_UPDATED_AT = datetime(2020, 1, 1, tzinfo=UTC)
OLD_UPDATED_AT_NAIVE = OLD_UPDATED_AT.replace(tzinfo=None)


@pytest.fixture()
def seeded(api_env):
    """Catalog with fixed timestamps so a no-op update is observable."""
    client, testing_session, auth = api_env
    headers = auth_headers(login(auth, role="admin"))
    with testing_session() as session:
        catalog = seed_catalog(session)
        catalog["biller"].updated_at = OLD_UPDATED_AT
        catalog["service"].updated_at = OLD_UPDATED_AT
        session.commit()
        ids = {
            "biller": catalog["biller"].id,
            "service": catalog["service"].id,
            "field": catalog["field"].id,
        }
    return client, testing_session, headers, ids


def _audit_count(session) -> int:
    return session.scalar(select(func.count()).select_from(AuditEntry))


@pytest.mark.parametrize(
    "payload",
    [{"name": None}, {"category": None}],
    ids=["name-null", "category-null"],
)
def test_biller_patch_rejects_explicit_null_for_non_nullable_fields(seeded, payload):
    client, testing_session, headers, ids = seeded

    response = client.patch(
        "/catalog/billers/ELECTROCO",
        json=payload,
        headers=headers,
    )

    assert response.status_code == 422
    with testing_session() as session:
        stored = session.get(Biller, ids["biller"])
        assert stored.name == "ElectroCo"
        assert stored.category is BillerCategory.ELECTRICITY
        assert stored.integration_style is IntegrationStyle.REST_SYNC
        assert stored.updated_at.replace(tzinfo=None) == OLD_UPDATED_AT_NAIVE
        assert _audit_count(session) == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"name": None},
        {"identifier_field": None},
        {"min_amount": None},
        {"max_amount": None},
        {"customer_sets_amount": None},
    ],
    ids=[
        "name-null",
        "identifier-field-null",
        "min-amount-null",
        "max-amount-null",
        "customer-sets-amount-null",
    ],
)
def test_service_patch_rejects_explicit_null_for_non_nullable_fields(seeded, payload):
    client, testing_session, headers, ids = seeded

    response = client.patch(
        "/catalog/services/electroco-prepaid",
        json=payload,
        headers=headers,
    )

    assert response.status_code == 422
    with testing_session() as session:
        stored = session.get(BillerService, ids["service"])
        assert stored.name == "Prepaid electricity"
        assert stored.identifier_field == "meter_number"
        assert stored.min_amount == Decimal("5.00")
        assert stored.max_amount == Decimal("10000.00")
        assert stored.customer_sets_amount is False
        assert stored.updated_at.replace(tzinfo=None) == OLD_UPDATED_AT_NAIVE
        assert _audit_count(session) == 0


@pytest.mark.parametrize(
    "payload",
    [
        {"name": None},
        {"label": None},
        {"display_order": None},
        {"is_required": None},
    ],
    ids=["name-null", "label-null", "display-order-null", "is-required-null"],
)
def test_input_field_patch_rejects_explicit_null_for_non_nullable_fields(seeded, payload):
    client, testing_session, headers, ids = seeded

    response = client.patch(
        f"/catalog/input-fields/{ids['field']}",
        json=payload,
        headers=headers,
    )

    assert response.status_code == 422
    with testing_session() as session:
        stored = session.get(ServiceInputField, ids["field"])
        assert stored.name == "meter_number"
        assert stored.label == "Meter number"
        assert stored.display_order == 1
        assert stored.is_required is True
        assert stored.validation_pattern == "^[0-9]{8}$"
        assert _audit_count(session) == 0


def test_biller_patch_explicit_null_clears_integration_style(seeded):
    client, testing_session, headers, ids = seeded

    response = client.patch(
        "/catalog/billers/ELECTROCO",
        json={"integration_style": None},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["integration_style"] is None
    with testing_session() as session:
        stored = session.get(Biller, ids["biller"])
        assert stored.integration_style is None
        assert stored.updated_at.replace(tzinfo=None) > OLD_UPDATED_AT_NAIVE
        assert _audit_count(session) == 1


def test_input_field_patch_explicit_null_clears_validation_pattern(seeded):
    client, testing_session, headers, ids = seeded

    response = client.patch(
        f"/catalog/input-fields/{ids['field']}",
        json={"validation_pattern": None},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["validation_pattern"] is None
    with testing_session() as session:
        stored = session.get(ServiceInputField, ids["field"])
        assert stored.validation_pattern is None
        assert _audit_count(session) == 1


def test_empty_biller_patch_is_a_no_op(seeded):
    client, testing_session, headers, ids = seeded

    response = client.patch("/catalog/billers/ELECTROCO", json={}, headers=headers)

    assert response.status_code == 200
    with testing_session() as session:
        stored = session.get(Biller, ids["biller"])
        assert stored.name == "ElectroCo"
        assert stored.category is BillerCategory.ELECTRICITY
        assert stored.integration_style is IntegrationStyle.REST_SYNC
        assert stored.updated_at.replace(tzinfo=None) == OLD_UPDATED_AT_NAIVE
        assert _audit_count(session) == 0


def test_identical_biller_patch_is_a_no_op(seeded):
    client, testing_session, headers, ids = seeded

    response = client.patch(
        "/catalog/billers/ELECTROCO",
        json={
            "name": "ElectroCo",
            "category": "ELECTRICITY",
            "integration_style": "REST_SYNC",
        },
        headers=headers,
    )

    assert response.status_code == 200
    with testing_session() as session:
        stored = session.get(Biller, ids["biller"])
        assert stored.name == "ElectroCo"
        assert stored.category is BillerCategory.ELECTRICITY
        assert stored.integration_style is IntegrationStyle.REST_SYNC
        assert stored.updated_at.replace(tzinfo=None) == OLD_UPDATED_AT_NAIVE
        assert _audit_count(session) == 0


def test_empty_service_patch_is_a_no_op(seeded):
    client, testing_session, headers, ids = seeded

    response = client.patch(
        "/catalog/services/electroco-prepaid",
        json={},
        headers=headers,
    )

    assert response.status_code == 200
    with testing_session() as session:
        stored = session.get(BillerService, ids["service"])
        assert stored.name == "Prepaid electricity"
        assert stored.identifier_field == "meter_number"
        assert stored.min_amount == Decimal("5.00")
        assert stored.max_amount == Decimal("10000.00")
        assert stored.customer_sets_amount is False
        assert stored.updated_at.replace(tzinfo=None) == OLD_UPDATED_AT_NAIVE
        assert _audit_count(session) == 0


def test_identical_service_patch_is_a_no_op(seeded):
    client, testing_session, headers, ids = seeded

    response = client.patch(
        "/catalog/services/electroco-prepaid",
        json={
            "name": "Prepaid electricity",
            "identifier_field": "meter_number",
            "min_amount": "5.00",
            "max_amount": "10000.00",
            "customer_sets_amount": False,
        },
        headers=headers,
    )

    assert response.status_code == 200
    with testing_session() as session:
        stored = session.get(BillerService, ids["service"])
        assert stored.name == "Prepaid electricity"
        assert stored.identifier_field == "meter_number"
        assert stored.min_amount == Decimal("5.00")
        assert stored.max_amount == Decimal("10000.00")
        assert stored.customer_sets_amount is False
        assert stored.updated_at.replace(tzinfo=None) == OLD_UPDATED_AT_NAIVE
        assert _audit_count(session) == 0


def test_empty_input_field_patch_is_a_no_op(seeded):
    client, testing_session, headers, ids = seeded

    response = client.patch(
        f"/catalog/input-fields/{ids['field']}",
        json={},
        headers=headers,
    )

    assert response.status_code == 200
    with testing_session() as session:
        stored = session.get(ServiceInputField, ids["field"])
        assert stored.name == "meter_number"
        assert stored.label == "Meter number"
        assert stored.display_order == 1
        assert stored.is_required is True
        assert stored.validation_pattern == "^[0-9]{8}$"
        assert _audit_count(session) == 0


def test_identical_input_field_patch_is_a_no_op(seeded):
    client, testing_session, headers, ids = seeded

    response = client.patch(
        f"/catalog/input-fields/{ids['field']}",
        json={
            "name": "meter_number",
            "label": "Meter number",
            "display_order": 1,
            "is_required": True,
            "validation_pattern": "^[0-9]{8}$",
        },
        headers=headers,
    )

    assert response.status_code == 200
    with testing_session() as session:
        stored = session.get(ServiceInputField, ids["field"])
        assert stored.name == "meter_number"
        assert stored.label == "Meter number"
        assert stored.display_order == 1
        assert stored.is_required is True
        assert stored.validation_pattern == "^[0-9]{8}$"
        assert _audit_count(session) == 0


def test_state_changing_biller_patch_creates_one_audit_entry(seeded):
    client, testing_session, headers, ids = seeded

    response = client.patch(
        "/catalog/billers/ELECTROCO",
        json={"name": "ElectroCo Egypt"},
        headers=headers,
    )

    assert response.status_code == 200
    with testing_session() as session:
        stored = session.get(Biller, ids["biller"])
        assert stored.name == "ElectroCo Egypt"
        assert stored.updated_at.replace(tzinfo=None) > OLD_UPDATED_AT_NAIVE
        (entry,) = session.scalars(select(AuditEntry)).all()
        assert entry.action == "BILLER_UPDATED"
        assert entry.object_id == str(ids["biller"])


def test_state_changing_service_patch_creates_one_audit_entry(seeded):
    client, testing_session, headers, ids = seeded

    response = client.patch(
        "/catalog/services/electroco-prepaid",
        json={"name": "Postpaid electricity"},
        headers=headers,
    )

    assert response.status_code == 200
    with testing_session() as session:
        stored = session.get(BillerService, ids["service"])
        assert stored.name == "Postpaid electricity"
        assert stored.updated_at.replace(tzinfo=None) > OLD_UPDATED_AT_NAIVE
        (entry,) = session.scalars(select(AuditEntry)).all()
        assert entry.action == "SERVICE_UPDATED"
        assert entry.object_id == str(ids["service"])


def test_state_changing_input_field_patch_creates_one_audit_entry(seeded):
    client, testing_session, headers, ids = seeded

    response = client.patch(
        f"/catalog/input-fields/{ids['field']}",
        json={"label": "Meter number (8 digits)"},
        headers=headers,
    )

    assert response.status_code == 200
    with testing_session() as session:
        stored = session.get(ServiceInputField, ids["field"])
        assert stored.label == "Meter number (8 digits)"
        (entry,) = session.scalars(select(AuditEntry)).all()
        assert entry.action == "INPUT_FIELD_UPDATED"
        assert entry.object_id == str(ids["field"])
