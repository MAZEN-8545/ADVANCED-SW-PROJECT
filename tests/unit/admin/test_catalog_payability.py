"""Admin catalog diagnostics for fee rules and biller adapter integration."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.admin.models import AdminRole
from app.admin.service import provision_admin
from app.biller_catalog.models import BillerCategory, IntegrationStyle
from app.biller_catalog.service import CatalogService
from app.fees_commissions.cache import FeeConfigCache
from app.fees_commissions.repository import FeeConfigRepository
from app.fees_commissions.service import ConfiguredFeeService
from app.main import create_app
from app.shared.auth import TokenAuth
from app.shared.db import Base, get_session

SECRET = "admin-catalog-payability-secret-at-least-32-characters"
PASSWORD = "CorrectHorse1!"


def _sqlite_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _disable_pysqlite_implicit_transactions(dbapi_connection, _record):
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin_explicitly(connection):
        connection.exec_driver_sql("BEGIN")

    return engine


@pytest.fixture()
def catalog_env():
    engine = _sqlite_engine()
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)
    auth = TokenAuth(SECRET, ttl_seconds=300)
    fee_repository = FeeConfigRepository()
    fee_service = ConfiguredFeeService(fee_repository, FeeConfigCache(fee_repository))
    application = create_app(auth=auth, fee_config_service=fee_service)

    def override():
        with sessions() as session:
            yield session

    application.dependency_overrides[get_session] = override
    with TestClient(application, raise_server_exceptions=False) as client:
        yield SimpleNamespace(client=client, sessions=sessions, auth=auth)
    application.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _login(client, sessions):
    with sessions.begin() as session:
        account, created = provision_admin(
            session,
            username="catalog.admin",
            display_name="Catalog Admin",
            password=PASSWORD,
            role=AdminRole.ADMIN,
        )
        assert created is True
        assert account.role is AdminRole.ADMIN
    response = client.post(
        "/auth/admin/token", json={"username": "catalog.admin", "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return _headers(response.json()["access_token"])


def _seed_catalog(sessions):
    with sessions.begin() as session:
        catalog = CatalogService(session)
        electroco = catalog.create_biller(
            code="ELECTROCO",
            name="ElectroCo",
            category=BillerCategory.ELECTRICITY,
            integration_style=IntegrationStyle.REST_SYNC,
        )
        catalog.create_service(
            electroco.id,
            public_id="electro-missing",
            name="Electricity without fee rule",
            identifier_field="meter_number",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("1000.00"),
        )
        aquaco = catalog.create_biller(
            code="AQUACO",
            name="AquaCo",
            category=BillerCategory.WATER,
            integration_style=IntegrationStyle.SOAP_XML,
        )
        catalog.create_service(
            aquaco.id,
            public_id="aquaco-missing",
            name="Water without fee rule",
            identifier_field="meter_number",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("1000.00"),
        )
        gasco = catalog.create_biller(
            code="GASCO",
            name="GasCo",
            category=BillerCategory.WATER,
            integration_style=IntegrationStyle.REST_SYNC,
        )
        catalog.create_service(
            gasco.id,
            public_id="gasco-prepaid",
            name="Gas prepaid",
            identifier_field="meter_number",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("1000.00"),
        )


def _catalog_by_code(client, headers) -> dict[str, dict]:
    response = client.get("/api/admin/catalog/billers", headers=headers)
    assert response.status_code == 200, response.text
    return {biller["code"]: biller for biller in response.json()["billers"]}


def test_admin_catalog_reports_missing_fee_rules_and_unsupported_billers(catalog_env):
    _seed_catalog(catalog_env.sessions)
    headers = _login(catalog_env.client, catalog_env.sessions)

    billers = _catalog_by_code(catalog_env.client, headers)

    electroco = billers["ELECTROCO"]
    assert electroco["adapter_supported"] is True
    assert electroco["services"][0]["public_id"] == "electro-missing"
    assert electroco["services"][0]["fee_rule_configured"] is False

    aquaco = billers["AQUACO"]
    assert aquaco["adapter_supported"] is True
    assert aquaco["services"][0]["fee_rule_configured"] is False

    gasco = billers["GASCO"]
    assert gasco["adapter_supported"] is False
    assert gasco["services"][0]["fee_rule_configured"] is False


def test_configuring_a_catalog_fee_rule_makes_service_report_payable_fee_config(
    catalog_env,
):
    _seed_catalog(catalog_env.sessions)
    client = catalog_env.client
    headers = _login(client, catalog_env.sessions)

    service_rule = client.put(
        "/api/admin/fees/rules/electro-missing",
        headers=headers,
        json={
            "reason": "Configure newly created catalog service fee",
            "rule": {"type": "fixed", "amount": "2.50"},
        },
    )
    assert service_rule.status_code == 200, service_rule.text
    biller_rule = client.put(
        "/api/admin/fees/rules/AQUACO",
        headers=headers,
        json={
            "reason": "Configure AquaCo fallback fee",
            "rule": {"type": "fixed", "amount": "3.00"},
        },
    )
    assert biller_rule.status_code == 200, biller_rule.text

    billers = _catalog_by_code(client, headers)

    assert billers["ELECTROCO"]["services"][0]["fee_rule_configured"] is True
    assert billers["AQUACO"]["services"][0]["fee_rule_configured"] is True
    assert billers["GASCO"]["services"][0]["fee_rule_configured"] is False
