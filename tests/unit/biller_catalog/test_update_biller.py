"""Service tests for updating billers (US-08)."""

from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.biller_catalog.errors import (
    BillerNotFoundError,
    CatalogError,
    InvalidBillerCategoryError,
    InvalidBillerNameError,
    InvalidIntegrationStyleError,
)
from app.biller_catalog.models import Biller, BillerCategory, IntegrationStyle
from app.biller_catalog.service import CatalogService


def _create(session, **overrides) -> Biller:
    values = {
        "code": "ELECTROCO",
        "name": "ElectroCo",
        "category": BillerCategory.ELECTRICITY,
        "integration_style": IntegrationStyle.REST_SYNC,
    }
    values.update(overrides)
    return CatalogService(session).create_biller(**values)


def _count(session) -> int:
    return session.scalar(select(func.count()).select_from(Biller))


def test_update_biller_changes_the_name(db_session):
    biller = _create(db_session)

    updated = CatalogService(db_session).update_biller(biller.id, name="ElectroCo Egypt")

    assert updated is biller
    assert updated.name == "ElectroCo Egypt"


def test_update_biller_strips_name_whitespace(db_session):
    biller = _create(db_session)

    CatalogService(db_session).update_biller(biller.id, name="  ElectroCo Egypt  ")
    db_session.expire_all()

    assert db_session.get(Biller, biller.id).name == "ElectroCo Egypt"


def test_update_biller_accepts_a_name_at_the_length_limit(db_session):
    biller = _create(db_session)
    name = "N" * 120

    assert CatalogService(db_session).update_biller(biller.id, name=name).name == name


@pytest.mark.parametrize("name", ["", "   ", "N" * 121])
def test_update_biller_rejects_invalid_names(db_session, name):
    biller = _create(db_session)

    with pytest.raises(InvalidBillerNameError):
        CatalogService(db_session).update_biller(biller.id, name=name)

    assert biller.name == "ElectroCo"


def test_update_biller_changes_the_category(db_session):
    biller = _create(db_session)

    updated = CatalogService(db_session).update_biller(biller.id, category=BillerCategory.WATER)

    assert updated.category is BillerCategory.WATER


@pytest.mark.parametrize("category", ["SOLAR", 1])
def test_update_biller_rejects_unknown_categories(db_session, category):
    biller = _create(db_session)

    with pytest.raises(InvalidBillerCategoryError):
        CatalogService(db_session).update_biller(biller.id, category=category)

    assert biller.category is BillerCategory.ELECTRICITY


def test_update_biller_changes_the_integration_style(db_session):
    biller = _create(db_session)

    updated = CatalogService(db_session).update_biller(
        biller.id, integration_style=IntegrationStyle.SOAP_XML
    )

    assert updated.integration_style is IntegrationStyle.SOAP_XML


def test_update_biller_clears_the_integration_style_when_none_is_given(db_session):
    biller = _create(db_session)

    updated = CatalogService(db_session).update_biller(biller.id, integration_style=None)

    assert updated.integration_style is None


@pytest.mark.parametrize("style", ["XML", "", 0])
def test_update_biller_rejects_unknown_integration_styles(db_session, style):
    biller = _create(db_session)

    with pytest.raises(InvalidIntegrationStyleError):
        CatalogService(db_session).update_biller(biller.id, integration_style=style)

    assert biller.integration_style is IntegrationStyle.REST_SYNC


def test_invalid_category_does_not_leave_the_name_modified(db_session):
    biller = _create(db_session)

    with pytest.raises(InvalidBillerCategoryError):
        CatalogService(db_session).update_biller(
            biller.id, name="ElectroCo Egypt", category="SOLAR"
        )

    assert biller.name == "ElectroCo"
    assert biller.category is BillerCategory.ELECTRICITY


def test_invalid_integration_style_does_not_leave_the_name_modified(db_session):
    biller = _create(db_session)

    with pytest.raises(InvalidIntegrationStyleError):
        CatalogService(db_session).update_biller(
            biller.id, name="ElectroCo Egypt", integration_style="XML"
        )

    assert biller.name == "ElectroCo"
    assert biller.integration_style is IntegrationStyle.REST_SYNC


def test_session_remains_usable_after_validation_errors(db_session):
    biller = _create(db_session)
    service = CatalogService(db_session)

    with pytest.raises(InvalidBillerCategoryError):
        service.update_biller(biller.id, name="Should not save", category="SOLAR")
    with pytest.raises(InvalidIntegrationStyleError):
        service.update_biller(biller.id, name="Should not save", integration_style="XML")

    updated = service.update_biller(
        biller.id,
        name="ElectroCo Egypt",
        category=BillerCategory.WATER,
        integration_style=IntegrationStyle.SOAP_XML,
    )
    db_session.expire_all()
    stored = db_session.get(Biller, biller.id)

    assert updated.name == "ElectroCo Egypt"
    assert stored.name == "ElectroCo Egypt"
    assert stored.category is BillerCategory.WATER
    assert stored.integration_style is IntegrationStyle.SOAP_XML


def test_omitted_fields_keep_their_current_values(db_session):
    biller = _create(db_session)

    updated = CatalogService(db_session).update_biller(biller.id, name="ElectroCo Egypt")

    assert updated.name == "ElectroCo Egypt"
    assert updated.category is BillerCategory.ELECTRICITY
    assert updated.integration_style is IntegrationStyle.REST_SYNC


def test_update_biller_can_change_every_editable_field(db_session):
    biller = _create(db_session)

    updated = CatalogService(db_session).update_biller(
        biller.id,
        name="AquaCo",
        category=BillerCategory.WATER,
        integration_style=IntegrationStyle.REST_ASYNC_CALLBACK,
    )

    assert updated.name == "AquaCo"
    assert updated.category is BillerCategory.WATER
    assert updated.integration_style is IntegrationStyle.REST_ASYNC_CALLBACK


def test_update_biller_requires_an_existing_biller(db_session):
    with pytest.raises(BillerNotFoundError):
        CatalogService(db_session).update_biller(uuid4(), name="Missing")


def test_update_biller_does_not_accept_a_code_change(db_session):
    biller = _create(db_session)

    with pytest.raises(TypeError):
        CatalogService(db_session).update_biller(biller.id, code="AQUACO")

    assert biller.code == "ELECTROCO"


def test_update_biller_changes_updated_at(db_session):
    biller = _create(db_session)
    old = datetime(2000, 1, 1)
    biller.updated_at = old
    db_session.flush()

    CatalogService(db_session).update_biller(biller.id, name="ElectroCo Egypt")
    db_session.expire_all()
    stored = db_session.get(Biller, biller.id)

    assert stored.updated_at is not None
    assert stored.updated_at.replace(tzinfo=None) > old


def test_update_biller_does_not_commit(db_session):
    biller = _create(db_session)

    CatalogService(db_session).update_biller(biller.id, name="ElectroCo Egypt")
    db_session.rollback()

    assert _count(db_session) == 0


@pytest.mark.parametrize(
    "error_type",
    [
        BillerNotFoundError,
        InvalidBillerNameError,
        InvalidBillerCategoryError,
        InvalidIntegrationStyleError,
    ],
)
def test_update_errors_share_the_catalog_base(error_type):
    assert issubclass(error_type, CatalogError)
