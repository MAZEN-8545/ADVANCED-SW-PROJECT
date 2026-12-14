"""Service tests for enabling and disabling billers (US-09)."""

from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.biller_catalog.errors import BillerNotFoundError
from app.biller_catalog.models import (
    Biller,
    BillerCategory,
    BillerService,
    IntegrationStyle,
)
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


def _stored(session, biller_id) -> Biller:
    session.expire_all()
    return session.get(Biller, biller_id)


def _with_old_timestamp(session, biller) -> datetime:
    old = datetime(2000, 1, 1)
    biller.updated_at = old
    session.flush()
    return old


def test_set_biller_active_disables_an_active_biller(db_session):
    biller = _create(db_session)

    updated = CatalogService(db_session).set_biller_active(biller.id, is_active=False)

    assert updated is biller
    assert updated.active is False
    stored = _stored(db_session, biller.id)
    assert stored.active is False
    assert stored.code == "ELECTROCO"
    assert stored.name == "ElectroCo"


def test_set_biller_active_reenables_a_disabled_biller(db_session):
    biller = _create(db_session)
    service = CatalogService(db_session)
    service.set_biller_active(biller.id, False)

    updated = service.set_biller_active(biller.id, True)

    assert updated.active is True
    assert _stored(db_session, biller.id).active is True


def test_set_biller_active_updates_updated_at_when_the_state_changes(db_session):
    biller = _create(db_session)
    old = _with_old_timestamp(db_session, biller)

    CatalogService(db_session).set_biller_active(biller.id, False)
    stored = _stored(db_session, biller.id)

    assert stored.active is False
    assert stored.updated_at is not None
    assert stored.updated_at.replace(tzinfo=None) > old


def test_set_biller_active_true_on_an_active_biller_keeps_updated_at(db_session):
    biller = _create(db_session)
    old = _with_old_timestamp(db_session, biller)

    CatalogService(db_session).set_biller_active(biller.id, True)
    stored = _stored(db_session, biller.id)

    assert stored.active is True
    assert stored.updated_at.replace(tzinfo=None) == old


def test_set_biller_active_is_idempotent_after_disabling(db_session):
    biller = _create(db_session)
    old = _with_old_timestamp(db_session, biller)
    service = CatalogService(db_session)

    service.set_biller_active(biller.id, False)
    db_session.expire_all()
    changed_at = db_session.get(Biller, biller.id).updated_at

    service.set_biller_active(biller.id, False)

    assert biller.updated_at == changed_at
    stored = _stored(db_session, biller.id)
    assert stored.active is False
    assert stored.updated_at == changed_at
    assert changed_at.replace(tzinfo=None) > old


def test_set_biller_active_requires_an_existing_biller(db_session):
    with pytest.raises(BillerNotFoundError):
        CatalogService(db_session).set_biller_active(uuid4(), False)


def test_set_biller_active_does_not_change_its_services(db_session):
    biller = _create(db_session)
    service_row = BillerService(
        biller_id=biller.id,
        public_id="electroco-prepaid",
        name="Prepaid electricity",
        identifier_field="meter_number",
        min_amount=Decimal("5.00"),
        max_amount=Decimal("10000.00"),
    )
    db_session.add(service_row)
    db_session.flush()

    CatalogService(db_session).set_biller_active(biller.id, False)
    db_session.expire_all()

    assert db_session.get(BillerService, service_row.id).active is True


def test_set_biller_active_does_not_commit(db_session):
    biller = _create(db_session)
    db_session.commit()

    CatalogService(db_session).set_biller_active(biller.id, False)
    db_session.rollback()
    db_session.expire_all()

    assert db_session.get(Biller, biller.id).active is True
