"""Public Catalog read API (US-10 / FR-7)."""

from decimal import Decimal

from app.biller_catalog.models import BillerCategory

from ._api_helpers import seed_biller, seed_field, seed_service


def test_public_can_list_active_billers_with_services_and_input_fields(api_env):
    client, testing_session, _ = api_env
    with testing_session() as session:
        biller = seed_biller(session)
        service = seed_service(session, biller)
        seed_field(session, service)
        session.commit()

    response = client.get("/catalog/billers")

    assert response.status_code == 200
    assert response.json() == [
        {
            "code": "ELECTROCO",
            "name": "ElectroCo",
            "category": "ELECTRICITY",
            "services": [
                {
                    "public_id": "electroco-prepaid",
                    "name": "Prepaid electricity",
                    "identifier_field": "meter_number",
                    "min_amount": "5.00",
                    "max_amount": "10000.00",
                    "customer_sets_amount": False,
                    "input_fields": [
                        {
                            "name": "meter_number",
                            "label": "Meter number",
                            "display_order": 1,
                            "is_required": True,
                            "validation_pattern": "^[0-9]{8}$",
                        }
                    ],
                }
            ],
        }
    ]


def test_inactive_billers_and_services_are_not_listed(api_env):
    client, testing_session, _ = api_env
    with testing_session() as session:
        visible = seed_biller(session, code="VISIBLE", name="Visible")
        visible_service = seed_service(session, visible, public_id="visible-active")
        seed_field(session, visible_service)
        seed_service(session, visible, public_id="visible-disabled", active=False)

        hidden = seed_biller(session, code="HIDDEN", name="Hidden", active=False)
        seed_service(session, hidden, public_id="hidden-active")
        session.commit()

    body = client.get("/catalog/billers").json()

    assert [biller["code"] for biller in body] == ["VISIBLE"]
    assert [service["public_id"] for service in body[0]["services"]] == ["visible-active"]


def test_empty_catalog_returns_an_empty_list(api_env):
    client, _, _ = api_env

    response = client.get("/catalog/billers")

    assert response.status_code == 200
    assert response.json() == []


def test_list_ordering_is_deterministic(api_env):
    client, testing_session, _ = api_env
    with testing_session() as session:
        zulu = seed_biller(
            session,
            code="ZULU",
            name="Zulu",
            category=BillerCategory.WATER,
            active=True,
        )
        alpha = seed_biller(
            session,
            code="ALPHA",
            name="Alpha",
            category=BillerCategory.MOBILE,
            active=True,
        )
        zulu_service = seed_service(session, zulu, public_id="z-service")
        seed_field(session, zulu_service)
        service = seed_service(
            session,
            alpha,
            public_id="a-service",
            identifier_field="alpha",
        )
        seed_field(session, service, name="beta", display_order=2)
        seed_field(session, service, name="zeta", display_order=1)
        seed_field(session, service, name="alpha", display_order=1)
        session.commit()

    body = client.get("/catalog/billers").json()

    assert [biller["code"] for biller in body] == ["ALPHA", "ZULU"]
    assert [service["public_id"] for service in body[0]["services"]] == ["a-service"]
    assert [field["name"] for field in body[0]["services"][0]["input_fields"]] == [
        "alpha",
        "zeta",
        "beta",
    ]


def test_amounts_are_exact_decimal_strings(api_env):
    client, testing_session, _ = api_env
    with testing_session() as session:
        biller = seed_biller(session)
        service = seed_service(
            session,
            biller,
            min_amount=Decimal("5.50"),
            max_amount=Decimal("999.99"),
        )
        seed_field(session, service)
        session.commit()

    service = client.get("/catalog/billers").json()[0]["services"][0]

    assert service["min_amount"] == "5.50"
    assert service["max_amount"] == "999.99"
