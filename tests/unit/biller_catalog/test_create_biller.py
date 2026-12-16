"""Service tests for creating billers (US-08)."""

import pytest
from sqlalchemy import func, select

from app.biller_catalog.errors import (
    BillerCodeAlreadyExistsError,
    CatalogError,
    InvalidBillerCategoryError,
    InvalidBillerCodeError,
    InvalidBillerNameError,
    InvalidIntegrationStyleError,
)
from app.biller_catalog.models import Biller, BillerCategory, IntegrationStyle
from app.biller_catalog.service import CatalogService


def _create(db_session, **overrides) -> Biller:
    values = {
        "code": "ELECTROCO",
        "name": "ElectroCo",
        "category": BillerCategory.ELECTRICITY,
    }
    values.update(overrides)
    return CatalogService(db_session).create_biller(**values)


def _count(session) -> int:
    return session.scalar(select(func.count()).select_from(Biller))


def test_create_biller_persists_an_active_biller(db_session):
    biller = _create(db_session)

    assert biller.id is not None
    assert biller.code == "ELECTROCO"
    assert biller.name == "ElectroCo"
    assert biller.category is BillerCategory.ELECTRICITY
    assert biller.integration_style is None
    assert biller.active is True
    assert _count(db_session) == 1


def test_create_biller_strips_code_whitespace(db_session):
    biller = _create(db_session, code="  ELECTROCO  ")
    db_session.expire_all()

    assert db_session.get(Biller, biller.id).code == "ELECTROCO"


def test_create_biller_accepts_a_code_at_the_length_limit(db_session):
    code = "A" * 32

    assert _create(db_session, code=code).code == code


@pytest.mark.parametrize("code", ["", "   ", "A" * 33])
def test_create_biller_rejects_invalid_codes(db_session, code):
    with pytest.raises(InvalidBillerCodeError):
        _create(db_session, code=code)

    assert _count(db_session) == 0


def test_create_biller_strips_name_whitespace(db_session):
    biller = _create(db_session, name="  ElectroCo  ")
    db_session.expire_all()

    assert db_session.get(Biller, biller.id).name == "ElectroCo"


def test_create_biller_accepts_a_name_at_the_length_limit(db_session):
    name = "N" * 120

    assert _create(db_session, name=name).name == name


@pytest.mark.parametrize("name", ["", "   ", "N" * 121])
def test_create_biller_rejects_invalid_names(db_session, name):
    with pytest.raises(InvalidBillerNameError):
        _create(db_session, name=name)

    assert _count(db_session) == 0


@pytest.mark.parametrize("category", list(BillerCategory))
def test_create_biller_accepts_every_category(db_session, category):
    biller = _create(db_session, code=f"BILLER-{category.value}", category=category)

    assert biller.category is category


@pytest.mark.parametrize("category", ["SOLAR", None])
def test_create_biller_rejects_unknown_categories(db_session, category):
    with pytest.raises(InvalidBillerCategoryError):
        _create(db_session, category=category)

    assert _count(db_session) == 0


@pytest.mark.parametrize("style", list(IntegrationStyle))
def test_create_biller_accepts_every_integration_style(db_session, style):
    biller = _create(db_session, code=f"B-{style.value}", integration_style=style)

    assert biller.integration_style is style


def test_create_biller_allows_no_integration_style(db_session):
    biller = _create(db_session, integration_style=None)

    assert biller.integration_style is None


@pytest.mark.parametrize("style", ["XML", "", 0])
def test_create_biller_rejects_unknown_integration_styles(db_session, style):
    with pytest.raises(InvalidIntegrationStyleError):
        _create(db_session, integration_style=style)

    assert _count(db_session) == 0


def test_create_biller_rejects_a_duplicate_code(db_session):
    _create(db_session)

    with pytest.raises(BillerCodeAlreadyExistsError):
        _create(db_session, name="Duplicate")

    assert _count(db_session) == 1


def test_create_biller_treats_stripped_codes_as_duplicates(db_session):
    _create(db_session, code="ELECTROCO")

    with pytest.raises(BillerCodeAlreadyExistsError):
        _create(db_session, code="  ELECTROCO  ", name="Duplicate")

    assert _count(db_session) == 1


def test_concurrent_duplicate_is_translated_and_session_stays_usable(db_session, monkeypatch):
    service = CatalogService(db_session)
    service.create_biller(code="AQUACO", name="AquaCo", category=BillerCategory.WATER)

    original = CatalogService._biller_id_for_code
    checks = 0

    def miss_the_existing_row_once(self, code):
        nonlocal checks
        checks += 1
        return None if checks == 1 else original(self, code)

    monkeypatch.setattr(CatalogService, "_biller_id_for_code", miss_the_existing_row_once)

    with pytest.raises(BillerCodeAlreadyExistsError):
        service.create_biller(code="AQUACO", name="AquaCo clone", category=BillerCategory.WATER)

    assert checks == 2
    assert _count(db_session) == 1

    biller = service.create_biller(
        code="ELECTROCO", name="ElectroCo", category=BillerCategory.ELECTRICITY
    )

    assert biller.id is not None


def test_create_biller_does_not_commit(db_session):
    _create(db_session)

    db_session.rollback()

    assert _count(db_session) == 0


@pytest.mark.parametrize(
    "error_type",
    [
        InvalidBillerCodeError,
        InvalidBillerNameError,
        InvalidBillerCategoryError,
        InvalidIntegrationStyleError,
        BillerCodeAlreadyExistsError,
    ],
)
def test_catalog_errors_share_a_base(error_type):
    assert issubclass(error_type, CatalogError)
