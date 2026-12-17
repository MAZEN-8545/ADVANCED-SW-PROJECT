"""Shared audit integration for Catalog admin writes (US-30 / FR-25 / NFR-5)."""

from uuid import uuid4

from sqlalchemy import func, select

from app.biller_catalog.models import Biller, BillerService
from app.shared.audit import AuditEntry

from ._api_helpers import (
    auth_headers,
    biller_payload,
    field_payload,
    login,
    seed_biller,
    seed_catalog,
    seed_service,
    service_payload,
)


def _admin(auth, account_id=None) -> tuple[str, dict[str, str]]:
    actor = account_id or uuid4()
    token = login(auth, role="admin", account_id=actor)
    return actor, auth_headers(token)


def _entries(session, action: str) -> list[AuditEntry]:
    return list(
        session.scalars(
            select(AuditEntry).where(AuditEntry.action == action).order_by(AuditEntry.id)
        )
    )


def test_biller_creation_is_audited_with_the_principal_actor(api_env):
    client, testing_session, auth = api_env
    actor, headers = _admin(auth)

    response = client.post("/catalog/billers", json=biller_payload(), headers=headers)

    assert response.status_code == 201
    with testing_session() as session:
        biller = session.scalar(select(Biller).where(Biller.code == "ELECTROCO"))
        (entry,) = _entries(session, "BILLER_CREATED")
        assert entry.actor_id == actor
        assert entry.actor_role == "admin"
        assert entry.object_type == "biller"
        assert entry.object_id == str(biller.id)
        assert entry.details["code"] == "ELECTROCO"


def test_biller_update_and_activation_are_audited(api_env):
    client, testing_session, auth = api_env
    actor, headers = _admin(auth)
    with testing_session() as session:
        seeded = seed_catalog(session)
    biller_id = seeded["biller"].id

    assert (
        client.patch(
            "/catalog/billers/ELECTROCO", json={"name": "ElectroCo Egypt"}, headers=headers
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/catalog/billers/ELECTROCO/active", json={"active": False}, headers=headers
        ).status_code
        == 200
    )

    with testing_session() as session:
        updated, deactivated = _entries(session, "BILLER_UPDATED") + _entries(
            session, "BILLER_DEACTIVATED"
        )
        assert updated.actor_id == actor
        assert updated.actor_role == "admin"
        assert updated.object_id == str(biller_id)
        assert updated.details["name"] == "ElectroCo Egypt"
        assert deactivated.actor_id == actor
        assert deactivated.object_id == str(biller_id)
        assert deactivated.details["active"] is False


def test_service_create_update_and_activation_are_audited(api_env):
    client, testing_session, auth = api_env
    actor, headers = _admin(auth)
    with testing_session() as session:
        seed_biller(session)
        session.commit()

    created = client.post(
        "/catalog/billers/ELECTROCO/services", json=service_payload(), headers=headers
    )
    updated = client.patch(
        "/catalog/services/electroco-prepaid", json={"name": "Postpaid"}, headers=headers
    )
    deactivated = client.put(
        "/catalog/services/electroco-prepaid/active",
        json={"active": False},
        headers=headers,
    )

    assert (created.status_code, updated.status_code, deactivated.status_code) == (201, 200, 200)
    with testing_session() as session:
        service = session.scalar(
            select(BillerService).where(BillerService.public_id == "electroco-prepaid")
        )
        (created_entry,) = _entries(session, "SERVICE_CREATED")
        (updated_entry,) = _entries(session, "SERVICE_UPDATED")
        (deactivated_entry,) = _entries(session, "SERVICE_DEACTIVATED")
        for entry in (created_entry, updated_entry, deactivated_entry):
            assert entry.actor_id == actor
            assert entry.actor_role == "admin"
            assert entry.object_type == "biller_service"
            assert entry.object_id == str(service.id)
        assert created_entry.details["public_id"] == "electroco-prepaid"
        assert updated_entry.details["name"] == "Postpaid"
        assert deactivated_entry.details["active"] is False


def test_input_field_add_update_remove_are_audited(api_env):
    client, testing_session, auth = api_env
    actor, headers = _admin(auth)
    with testing_session() as session:
        biller = seed_biller(session)
        seed_service(session, biller)
        session.commit()

    created = client.post(
        "/catalog/services/electroco-prepaid/fields",
        json=field_payload(name="account_number", label="Account number"),
        headers=headers,
    )
    assert created.status_code == 201
    field_id = created.json()["id"]
    assert (
        client.patch(
            f"/catalog/input-fields/{field_id}",
            json={"label": "Account number (6 digits)"},
            headers=headers,
        ).status_code
        == 200
    )
    assert client.delete(f"/catalog/input-fields/{field_id}", headers=headers).status_code == 204

    with testing_session() as session:
        added, updated, removed = (
            _entries(session, "INPUT_FIELD_ADDED")
            + _entries(session, "INPUT_FIELD_UPDATED")
            + _entries(session, "INPUT_FIELD_REMOVED")
        )
        for entry in (added, updated, removed):
            assert entry.actor_id == actor
            assert entry.actor_role == "admin"
            assert entry.object_type == "service_input_field"
            assert entry.object_id == field_id
        assert added.details["name"] == "account_number"
        assert updated.details["label"] == "Account number (6 digits)"
        assert removed.details["name"] == "account_number"


def test_failed_operations_create_no_audit_records(api_env):
    client, testing_session, auth = api_env
    _, headers = _admin(auth)
    with testing_session() as session:
        seed_catalog(session)

    duplicate = client.post("/catalog/billers", json=biller_payload(), headers=headers)
    invalid = client.post(
        "/catalog/billers/ELECTROCO/services",
        json=service_payload(public_id="bad-amount", min_amount="5.001"),
        headers=headers,
    )
    missing = client.patch("/catalog/billers/MISSING", json={"name": "Nope"}, headers=headers)
    anonymous = client.post("/catalog/billers", json=biller_payload(code="NOAUTH"))

    assert (duplicate.status_code, invalid.status_code, missing.status_code) == (409, 422, 404)
    assert anonymous.status_code == 401
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(AuditEntry)) == 0


def test_each_successful_write_creates_exactly_one_audit_record(api_env):
    client, testing_session, auth = api_env
    _, headers = _admin(auth)

    response = client.post("/catalog/billers", json=biller_payload(), headers=headers)

    assert response.status_code == 201
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(AuditEntry)) == 1


def test_audit_and_catalog_change_share_the_transaction(api_env, monkeypatch):
    client, testing_session, auth = api_env
    _, headers = _admin(auth)

    def explode(*_args, **_kwargs):
        raise RuntimeError("audit unavailable")

    monkeypatch.setattr(
        "app.biller_catalog.service.record_audit",
        explode,
        raising=False,
    )

    response = client.post("/catalog/billers", json=biller_payload(), headers=headers)

    assert response.status_code == 500
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(Biller)) == 0
        assert session.scalar(select(func.count()).select_from(AuditEntry)) == 0


def test_forged_actor_body_is_rejected_without_an_audit_record(api_env):
    client, testing_session, auth = api_env
    _, headers = _admin(auth)

    response = client.post(
        "/catalog/billers",
        json={
            **biller_payload(),
            "actor_id": str(uuid4()),
            "actor_role": "admin",
        },
        headers=headers,
    )

    assert response.status_code == 422
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(AuditEntry)) == 0


def test_forged_actor_headers_do_not_change_the_audit_actor(api_env):
    client, testing_session, auth = api_env
    actor, headers = _admin(auth)
    forged = {
        **headers,
        "X-Actor-Id": str(uuid4()),
        "X-Actor-Role": "admin",
    }

    response = client.post("/catalog/billers", json=biller_payload(), headers=forged)

    assert response.status_code == 201
    with testing_session() as session:
        (entry,) = _entries(session, "BILLER_CREATED")
        assert entry.actor_id == actor
        assert entry.actor_role == "admin"
