"""Service tests for enabling and disabling biller services (US-09)."""

from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.biller_catalog.errors import ServiceNotFoundError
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


def _with_old_timestamp(session, service) -> datetime:
    old = datetime(2000, 1, 1)
    service.updated_at = old
    session.flush()
    return old


def test_set_service_active_disables_an_active_service(db_session):
    service = _create(db_session)

    updated = CatalogService(db_session).set_service_active(service.id, is_active=False)

    assert updated is service
    assert updated.active is False
    stored = _stored(db_session, service.id)
    assert stored.active is False
    assert stored.name == "Prepaid electricity"


def test_set_service_active_reenables_a_disabled_service(db_session):
    service = _create(db_session)
    catalog = CatalogService(db_session)
    catalog.set_service_active(service.id, False)

    updated = catalog.set_service_active(service.id, True)

    assert updated.active is True
    assert _stored(db_session, service.id).active is True


def test_set_service_active_updates_updated_at_when_the_state_changes(db_session):
    service = _create(db_session)
    old = _with_old_timestamp(db_session, service)

    CatalogService(db_session).set_service_active(service.id, False)
    stored = _stored(db_session, service.id)

    assert stored.active is False
    assert stored.updated_at is not None
    assert stored.updated_at.replace(tzinfo=None) > old


def test_set_service_active_true_on_an_active_service_keeps_updated_at(db_session):
    service = _create(db_session)
    old = _with_old_timestamp(db_session, service)

    CatalogService(db_session).set_service_active(service.id, True)
    stored = _stored(db_session, service.id)

    assert stored.active is True
    assert stored.updated_at.replace(tzinfo=None) == old


def test_set_service_active_is_idempotent_after_disabling(db_session):
    service = _create(db_session)
    old = _with_old_timestamp(db_session, service)
    catalog = CatalogService(db_session)

    catalog.set_service_active(service.id, False)
    db_session.expire_all()
    changed_at = db_session.get(BillerService, service.id).updated_at

    catalog.set_service_active(service.id, False)

    assert service.updated_at == changed_at
    stored = _stored(db_session, service.id)
    assert stored.active is False
    assert stored.updated_at == changed_at
    assert changed_at.replace(tzinfo=None) > old


def test_set_service_active_requires_an_existing_service(db_session):
    with pytest.raises(ServiceNotFoundError):
        CatalogService(db_session).set_service_active(uuid4(), False)


def test_set_service_active_does_not_change_the_parent_biller(db_session):
    biller = _biller(db_session)
    service = _create(db_session, biller)

    CatalogService(db_session).set_service_active(service.id, False)
    db_session.expire_all()

    assert db_session.get(Biller, biller.id).active is True


def test_set_service_active_does_not_change_other_services(db_session):
    biller = _biller(db_session)
    service = _create(db_session, biller)
    sibling = _create(
        db_session,
        biller,
        public_id="electroco-postpaid",
        name="Postpaid electricity",
    )

    CatalogService(db_session).set_service_active(service.id, False)
    db_session.expire_all()

    assert db_session.get(BillerService, sibling.id).active is True


def test_set_service_active_does_not_commit(db_session):
    service = _create(db_session)
    db_session.commit()

    CatalogService(db_session).set_service_active(service.id, False)
    db_session.rollback()
    db_session.expire_all()

    assert db_session.get(BillerService, service.id).active is True
