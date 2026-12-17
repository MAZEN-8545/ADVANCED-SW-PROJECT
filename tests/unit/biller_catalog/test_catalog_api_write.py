"""Admin write API, authorization matrix and HTTP error mapping (US-08/US-09 / FR-6)."""

from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.biller_catalog.models import Biller, BillerService, ServiceInputField
from app.biller_catalog.service import CatalogService

from ._api_helpers import (
    auth_headers,
    biller_payload,
    field_payload,
    login,
    seed_biller,
    seed_catalog,
    seed_field,
    seed_service,
    service_payload,
)


def _admin_headers(auth) -> dict[str, str]:
    return auth_headers(login(auth, role="admin"))


def _send(client, method: str, path: str, payload, headers=None):
    kwargs = {"headers": headers} if headers else {}
    if payload is None:
        return getattr(client, method)(path, **kwargs)
    return getattr(client, method)(path, json=payload, **kwargs)


def _counts(session) -> tuple[int, int, int]:
    return (
        session.scalar(select(func.count()).select_from(Biller)),
        session.scalar(select(func.count()).select_from(BillerService)),
        session.scalar(select(func.count()).select_from(ServiceInputField)),
    )


@pytest.fixture()
def write_requests(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        seeded = seed_catalog(session)
    field_id = seeded["field_id"]
    return (
        client,
        testing_session,
        auth,
        [
            ("post", "/catalog/billers", biller_payload(code="NEWCO")),
            ("patch", "/catalog/billers/ELECTROCO", {"name": "Changed"}),
            ("put", "/catalog/billers/ELECTROCO/active", {"active": False}),
            (
                "post",
                "/catalog/billers/ELECTROCO/services",
                service_payload(public_id="new-service"),
            ),
            ("patch", "/catalog/services/electroco-prepaid", {"name": "Changed"}),
            ("put", "/catalog/services/electroco-prepaid/active", {"active": False}),
            (
                "post",
                "/catalog/services/electroco-prepaid/fields",
                field_payload(name="new_field", label="New field"),
            ),
            ("patch", f"/catalog/input-fields/{field_id}", {"label": "Changed"}),
            ("delete", f"/catalog/input-fields/{field_id}", None),
        ],
    )


@pytest.mark.parametrize("index", range(9))
def test_write_endpoints_require_authentication(write_requests, index):
    client, testing_session, _auth, requests = write_requests
    method, path, payload = requests[index]

    response = _send(client, method, path, payload)

    assert response.status_code == 401
    assert response.json() == {"detail": "authentication required"}
    with testing_session() as session:
        assert _counts(session) == (1, 1, 1)


@pytest.mark.parametrize("role", ["customer", "agent", "support"])
@pytest.mark.parametrize("index", range(9))
def test_non_admin_roles_cannot_write(write_requests, index, role):
    client, testing_session, auth, requests = write_requests
    method, path, payload = requests[index]
    token = login(auth, role=role)

    response = _send(client, method, path, payload, headers=auth_headers(token))

    assert response.status_code == 403
    assert response.json() == {"detail": "admin role required"}
    with testing_session() as session:
        assert _counts(session) == (1, 1, 1)


def test_admin_can_create_a_biller(api_env):
    client, testing_session, auth = api_env

    response = client.post(
        "/catalog/billers",
        json=biller_payload(),
        headers=_admin_headers(auth),
    )

    assert response.status_code == 201
    assert response.json() == {
        "code": "ELECTROCO",
        "name": "ElectroCo",
        "category": "ELECTRICITY",
        "integration_style": "REST_SYNC",
        "active": True,
    }
    with testing_session() as session:
        stored = session.scalar(select(Biller).where(Biller.code == "ELECTROCO"))
        assert stored is not None
        assert stored.name == "ElectroCo"


def test_admin_can_update_a_biller(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        seed_catalog(session)

    response = client.patch(
        "/catalog/billers/ELECTROCO",
        json={"name": "ElectroCo Egypt", "category": "WATER"},
        headers=_admin_headers(auth),
    )

    assert response.status_code == 200
    assert response.json()["name"] == "ElectroCo Egypt"
    assert response.json()["category"] == "WATER"
    assert response.json()["integration_style"] == "REST_SYNC"


def test_admin_can_clear_a_biller_integration_style(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        seed_catalog(session)

    response = client.patch(
        "/catalog/billers/ELECTROCO",
        json={"integration_style": None},
        headers=_admin_headers(auth),
    )

    assert response.status_code == 200
    assert response.json()["integration_style"] is None


def test_update_unknown_biller_returns_404(api_env):
    client, _, auth = api_env

    response = client.patch(
        "/catalog/billers/MISSING",
        json={"name": "Nope"},
        headers=_admin_headers(auth),
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "biller not found"}


def test_admin_can_deactivate_a_biller(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        seed_catalog(session)

    response = client.put(
        "/catalog/billers/ELECTROCO/active",
        json={"active": False},
        headers=_admin_headers(auth),
    )

    assert response.status_code == 200
    assert response.json()["active"] is False
    assert client.get("/catalog/billers").json() == []


def test_duplicate_biller_code_returns_409(api_env):
    client, testing_session, auth = api_env
    headers = _admin_headers(auth)
    first = client.post("/catalog/billers", json=biller_payload(), headers=headers)
    assert first.status_code == 201

    second = client.post(
        "/catalog/billers",
        json=biller_payload(name="Another"),
        headers=headers,
    )

    assert second.status_code == 409
    assert second.json() == {"detail": "biller code already registered"}
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(Biller)) == 1


@pytest.mark.parametrize(
    "payload",
    [
        biller_payload(name="   "),
        biller_payload(code="C" * 33),
        biller_payload(category="GAS"),
        {**biller_payload(), "unexpected": "field"},
        {**biller_payload(), "actor_id": str(uuid4())},
        {**biller_payload(), "id": str(uuid4())},
    ],
    ids=["blank-name", "long-code", "bad-category", "extra-field", "actor-id", "server-id"],
)
def test_invalid_biller_payloads_return_422(api_env, payload):
    client, testing_session, auth = api_env

    response = client.post(
        "/catalog/billers",
        json=payload,
        headers=_admin_headers(auth),
    )

    assert response.status_code == 422
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(Biller)) == 0


def test_admin_can_create_a_service(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        seed_biller(session)
        session.commit()

    response = client.post(
        "/catalog/billers/ELECTROCO/services",
        json=service_payload(),
        headers=_admin_headers(auth),
    )

    assert response.status_code == 201
    assert response.json() == {
        "public_id": "electroco-prepaid",
        "name": "Prepaid electricity",
        "identifier_field": "meter_number",
        "customer_sets_amount": False,
        "min_amount": "5.00",
        "max_amount": "10000.00",
        "active": True,
    }
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(BillerService)) == 1


def test_create_service_unknown_biller_returns_404(api_env):
    client, _, auth = api_env

    response = client.post(
        "/catalog/billers/MISSING/services",
        json=service_payload(),
        headers=_admin_headers(auth),
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "biller not found"}


def test_duplicate_service_public_id_returns_409(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        seed_catalog(session)

    response = client.post(
        "/catalog/billers/ELECTROCO/services",
        json=service_payload(),
        headers=_admin_headers(auth),
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "service public id already registered"}
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(BillerService)) == 1


@pytest.mark.parametrize(
    ("payload", "detail"),
    [
        (
            service_payload(min_amount="5.001"),
            "minimum amount must have at most 2 decimal places",
        ),
        (
            service_payload(min_amount="0.00"),
            "minimum amount must be greater than zero",
        ),
        (
            service_payload(min_amount="100.00", max_amount="5.00"),
            "maximum amount cannot be below the minimum amount",
        ),
    ],
)
def test_invalid_service_amounts_return_422(api_env, payload, detail):
    client, testing_session, auth = api_env
    with testing_session() as session:
        seed_biller(session)
        session.commit()

    response = client.post(
        "/catalog/billers/ELECTROCO/services",
        json=payload,
        headers=_admin_headers(auth),
    )

    assert response.status_code == 422
    assert response.json() == {"detail": detail}
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(BillerService)) == 0


def test_admin_can_update_a_service(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        seeded = seed_catalog(session)
        seed_field(
            session,
            seeded["service"],
            name="account_number",
            label="Account number",
            display_order=2,
        )
        session.commit()

    response = client.patch(
        "/catalog/services/electroco-prepaid",
        json={
            "name": "Postpaid electricity",
            "identifier_field": "account_number",
            "min_amount": "10.00",
            "max_amount": "500.00",
            "customer_sets_amount": True,
        },
        headers=_admin_headers(auth),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Postpaid electricity"
    assert body["identifier_field"] == "account_number"
    assert body["min_amount"] == "10.00"
    assert body["max_amount"] == "500.00"
    assert body["customer_sets_amount"] is True


def test_update_unknown_service_returns_404(api_env):
    client, _, auth = api_env

    response = client.patch(
        "/catalog/services/missing-service",
        json={"name": "Nope"},
        headers=_admin_headers(auth),
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "service not found"}


def test_admin_can_deactivate_a_service(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        seed_catalog(session)

    response = client.put(
        "/catalog/services/electroco-prepaid/active",
        json={"active": False},
        headers=_admin_headers(auth),
    )

    assert response.status_code == 200
    assert response.json()["active"] is False
    body = client.get("/catalog/billers").json()
    assert [service["public_id"] for service in body[0]["services"]] == []


def test_admin_can_add_an_input_field(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        biller = seed_biller(session)
        seed_service(session, biller)
        session.commit()

    response = client.post(
        "/catalog/services/electroco-prepaid/fields",
        json=field_payload(),
        headers=_admin_headers(auth),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "meter_number"
    assert body["label"] == "Meter number"
    assert body["display_order"] == 1
    assert body["is_required"] is True
    assert body["validation_pattern"] == "^[0-9]{8}$"
    assert isinstance(body["id"], str)
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(ServiceInputField)) == 1


def test_add_input_field_unknown_service_returns_404(api_env):
    client, _, auth = api_env

    response = client.post(
        "/catalog/services/missing-service/fields",
        json=field_payload(),
        headers=_admin_headers(auth),
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "service not found"}


def test_duplicate_input_field_name_returns_409(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        seed_catalog(session)

    response = client.post(
        "/catalog/services/electroco-prepaid/fields",
        json=field_payload(),
        headers=_admin_headers(auth),
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "input field name already registered"}


def test_admin_can_update_an_input_field(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        seeded = seed_catalog(session)
        field = seed_field(
            session,
            seeded["service"],
            name="account_number",
            label="Account number",
            display_order=2,
        )
        field_id = field.id
        session.commit()

    response = client.patch(
        f"/catalog/input-fields/{field_id}",
        json={
            "name": "phone_number",
            "label": "Phone number",
            "display_order": 3,
            "is_required": False,
            "validation_pattern": r"^\d{6}$",
        },
        headers=_admin_headers(auth),
    )

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(field_id)
    assert body["name"] == "phone_number"
    assert body["label"] == "Phone number"
    assert body["display_order"] == 3
    assert body["is_required"] is False
    assert body["validation_pattern"] == r"^\d{6}$"


def test_admin_can_clear_an_input_field_validation_pattern(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        seeded = seed_catalog(session)
    field_id = seeded["field_id"]

    response = client.patch(
        f"/catalog/input-fields/{field_id}",
        json={"validation_pattern": None},
        headers=_admin_headers(auth),
    )

    assert response.status_code == 200
    assert response.json()["validation_pattern"] is None


def test_update_input_field_duplicate_name_returns_409(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        seeded = seed_catalog(session)
        service = seeded["service"]
        field = seed_field(session, service, name="account_number", label="Account number")
        seed_field(
            session,
            service,
            name="phone_number",
            label="Phone number",
            display_order=3,
        )
        field_id = field.id
        session.commit()

    response = client.patch(
        f"/catalog/input-fields/{field_id}",
        json={"name": "phone_number"},
        headers=_admin_headers(auth),
    )

    assert response.status_code == 409
    assert response.json() == {"detail": "input field name already registered"}


def test_update_unknown_input_field_returns_404(api_env):
    client, _, auth = api_env

    response = client.patch(
        f"/catalog/input-fields/{uuid4()}",
        json={"label": "Nope"},
        headers=_admin_headers(auth),
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "input field not found"}


def test_admin_can_remove_an_input_field(api_env):
    client, testing_session, auth = api_env
    with testing_session() as session:
        biller = seed_biller(session)
        service = seed_service(session, biller, identifier_field="account_number")
        field = seed_field(session, service, name="meter_number", label="Meter number")
        field_id = field.id
        session.commit()

    response = client.delete(
        f"/catalog/input-fields/{field_id}",
        headers=_admin_headers(auth),
    )

    assert response.status_code == 204
    assert response.content == b""
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(ServiceInputField)) == 0


def test_remove_unknown_input_field_returns_404(api_env):
    client, _, auth = api_env

    response = client.delete(
        f"/catalog/input-fields/{uuid4()}",
        headers=_admin_headers(auth),
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "input field not found"}


def test_unexpected_errors_remain_server_errors(api_env, monkeypatch):
    client, testing_session, auth = api_env

    def explode(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(CatalogService, "create_biller", explode)

    response = client.post(
        "/catalog/billers",
        json=biller_payload(),
        headers=_admin_headers(auth),
    )

    assert response.status_code == 500
    with testing_session() as session:
        assert session.scalar(select(func.count()).select_from(Biller)) == 0
