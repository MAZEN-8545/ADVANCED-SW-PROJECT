"""Admin HTTP contracts for runtime fee and limit configuration (FR-24 / US-29)."""

from __future__ import annotations

import secrets
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.fees_commissions.cache import FeeConfigCache
from app.fees_commissions.models import FeeConfig, FeeConfigAudit
from app.fees_commissions.repository import FeeConfigRepository
from app.fees_commissions.service import ConfiguredFeeService
from app.fraud_checks.cache import FraudConfigCache
from app.fraud_checks.configured import ConfiguredFraudService
from app.fraud_checks.models import FraudConfig
from app.fraud_checks.repository import FraudConfigRepository
from app.main import create_app
from app.shared.audit import AuditEntry
from app.shared.auth import TokenAuth
from app.shared.db import Base, get_session

SECRET = secrets.token_urlsafe(48)

FEE_REPLACE = {
    "reason": "quarterly tariff review",
    "fees": {
        "electricity": {"type": "fixed", "amount": "3.00"},
        "mobile_topup": {
            "type": "percentage",
            "rate": "0.020",
            "minimum": "1.00",
            "rounding": "ROUND_HALF_UP",
        },
        "internet": {
            "type": "tiered",
            "tiers": [
                {"up_to": "200.00", "fee": "2.00"},
                {"above": "200.00", "fee": "4.00"},
            ],
        },
    },
    "promotion": {
        "biller": "electroco",
        "start_date": "2026-12-01",
        "end_date": "2026-12-31",
    },
    "commission": {"agent_share_of_fee": "0.40"},
}

LIMITS_REPLACE = {
    "reason": "risk committee review",
    "timezone": "Africa/Cairo",
    "limits": {
        "daily_payment_limit": {"basic": "6000.00", "verified": "35000.00"},
        "single_payment": {"min": "10.00", "max": "5000.00"},
    },
    "velocity": {"max_payments": 4, "window_seconds": 45, "block_minutes": 5},
}


@pytest.fixture()
def api_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)

    fee_repository = FeeConfigRepository()
    fee_service = ConfiguredFeeService(
        fee_repository,
        FeeConfigCache(fee_repository),
    )
    fraud_repository = FraudConfigRepository()
    fraud_service = ConfiguredFraudService(
        fraud_repository,
        FraudConfigCache(fraud_repository),
    )
    auth = TokenAuth(SECRET, ttl_seconds=300)
    application = create_app(
        auth=auth,
        fee_config_service=fee_service,
        fraud_config_service=fraud_service,
    )

    def override():
        with sessions() as session:
            yield session

    application.dependency_overrides[get_session] = override
    admin_id = uuid4()
    tokens = {
        role: auth.issue(uuid4(), role)
        for role in ("customer", "agent", "support", "admin")
    }
    tokens["admin"] = auth.issue(admin_id, "admin")
    with TestClient(application, raise_server_exceptions=False) as client:
        yield SimpleNamespace(
            client=client,
            sessions=sessions,
            auth=auth,
            admin_id=admin_id,
            tokens=tokens,
            fee_service=fee_service,
            fraud_service=fraud_service,
        )
    application.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_admin_config_routes_enforce_admin_role(api_env):
    client = api_env.client
    admin_requests = [
        ("get", "/api/admin/fees", None),
        ("put", "/api/admin/fees", FEE_REPLACE),
        (
            "put",
            "/api/admin/fees/rules/electricity",
            {"reason": "update", "rule": {"type": "fixed", "amount": "4.00"}},
        ),
        (
            "put",
            "/api/admin/fees/promotion",
            {"reason": "clear", "promotion": None},
        ),
        (
            "put",
            "/api/admin/fees/commission",
            {"reason": "update", "agent_share_of_fee": "0.40"},
        ),
        ("get", "/api/admin/limits", None),
        ("put", "/api/admin/limits", LIMITS_REPLACE),
        (
            "put",
            "/api/admin/limits/daily/basic",
            {"reason": "update", "amount": "5500.00"},
        ),
        (
            "put",
            "/api/admin/limits/single-payment",
            {"reason": "update", "min": "5.00", "max": "9000.00"},
        ),
        (
            "put",
            "/api/admin/limits/velocity",
            {
                "reason": "update",
                "max_payments": 5,
                "window_seconds": 60,
                "block_minutes": 10,
            },
        ),
    ]
    for method, path, body in admin_requests:
        response = client.request(method, path, json=body)
        assert response.status_code == 401, (method, path, response.text)
        assert response.json() == {"detail": "authentication required"}
        assert response.headers.get("www-authenticate") == "Bearer"
        for role in ("customer", "agent", "support"):
            response = client.request(
                method,
                path,
                headers=_headers(api_env.tokens[role]),
                json=body,
            )
            assert response.status_code == 403, (role, method, path, response.text)
            assert response.json() == {"detail": "admin role required"}

    for method, path, body in admin_requests:
        response = client.request(
            method,
            path,
            headers=_headers(api_env.tokens["admin"]),
            json=body,
        )
        assert response.status_code == 200, (method, path, response.text)


def test_fee_reads_defaults_and_replaces_the_full_document_with_audit(api_env):
    client = api_env.client
    headers = _headers(api_env.tokens["admin"])

    initial = client.get("/api/admin/fees", headers=headers)
    assert initial.status_code == 200
    initial_body = initial.json()
    assert initial_body["fees"]["electricity"]["amount"] == "2.50"
    assert initial_body["commission"]["agent_share_of_fee"] == "0.40"
    assert initial_body["promotion"]["biller"] is None

    replaced = client.put("/api/admin/fees", headers=headers, json=FEE_REPLACE)
    assert replaced.status_code == 200, replaced.text
    body = replaced.json()
    assert body["fees"]["electricity"]["amount"] == "3.00"
    assert body["fees"]["mobile_topup"]["rate"] == "0.020"
    assert body["fees"]["internet"]["tiers"][0]["fee"] == "2.00"
    assert body["promotion"]["biller"] == "electroco"
    assert body["promotion"]["start_date"] == "2026-12-01"
    assert body["commission"]["agent_share_of_fee"] == "0.40"

    with api_env.sessions() as session:
        row = session.get(FeeConfig, 1)
        assert row is not None
        assert row.version == 1
        assert row.updated_by == api_env.admin_id
        assert api_env.fee_service.current(session).fees["electricity"].amount == Decimal("3.00")

        fee_audit = session.scalars(select(FeeConfigAudit)).one()
        assert fee_audit.changed_by == api_env.admin_id
        assert fee_audit.action == "CONFIG_REPLACED"
        assert fee_audit.reason == "quarterly tariff review"
        assert fee_audit.version == 1

        shared = session.scalars(
            select(AuditEntry).where(AuditEntry.object_type == "fee_config")
        ).one()
        assert shared.actor_id == api_env.admin_id
        assert shared.actor_role == "admin"
        assert shared.action == "CONFIG_REPLACED"
        assert shared.reason == "quarterly tariff review"
        assert shared.object_id == "1"
        assert shared.details["version"] == 1
        assert shared.details["payload"]["fees"]["electricity"]["amount"] == "3.00"
        assert shared.details["previous_payload"] is None


def test_fee_partial_updates_are_audited_and_visible_to_the_next_quote(api_env):
    client = api_env.client
    headers = _headers(api_env.tokens["admin"])

    assert client.get("/api/admin/fees", headers=headers).status_code == 200
    rule = client.put(
        "/api/admin/fees/rules/electricity",
        headers=headers,
        json={"reason": "  tariff change  ", "rule": {"type": "fixed", "amount": "4.25"}},
    )
    assert rule.status_code == 200, rule.text
    assert rule.json()["fees"]["electricity"]["amount"] == "4.25"
    assert rule.json()["fees"]["water"]["amount"] == "2.50"
    assert rule.json()["commission"]["agent_share_of_fee"] == "0.40"

    commission = client.put(
        "/api/admin/fees/commission",
        headers=headers,
        json={"reason": "agent deal", "agent_share_of_fee": "0.55"},
    )
    assert commission.status_code == 200, commission.text
    assert commission.json()["commission"]["agent_share_of_fee"] == "0.55"

    promotion = client.put(
        "/api/admin/fees/promotion",
        headers=headers,
        json={
            "reason": "holiday campaign",
            "promotion": {
                "biller": "ELECTROCO",
                "start_date": "2026-12-20",
                "end_date": "2026-12-25",
            },
        },
    )
    assert promotion.status_code == 200, promotion.text
    assert promotion.json()["promotion"]["biller"] == "ELECTROCO"

    cleared = client.put(
        "/api/admin/fees/promotion",
        headers=headers,
        json={"reason": "campaign ended", "promotion": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["promotion"]["biller"] is None

    with api_env.sessions() as session:
        current = api_env.fee_service.current(session)
        assert current.fees["electricity"].amount == Decimal("4.25")
        assert current.commission.agent_share_of_fee == Decimal("0.55")
        assert current.promotion.biller is None

        fee_actions = list(
            session.scalars(select(FeeConfigAudit.action).order_by(FeeConfigAudit.version))
        )
        assert fee_actions == [
            "FEE_RULE_CHANGED",
            "COMMISSION_CHANGED",
            "PROMOTION_CHANGED",
            "PROMOTION_CHANGED",
        ]
        shared_actions = list(
            session.scalars(
                select(AuditEntry.action)
                .where(AuditEntry.object_type == "fee_config")
                .order_by(AuditEntry.id)
            )
        )
        assert shared_actions == fee_actions
        reasons = list(
            session.scalars(
                select(AuditEntry.reason)
                .where(AuditEntry.object_type == "fee_config")
                .order_by(AuditEntry.id)
            )
        )
        assert reasons[0] == "tariff change"


@pytest.mark.parametrize(
    "path, payload",
    [
        (
            "/api/admin/fees",
            {**FEE_REPLACE, "reason": "   "},
        ),
        (
            "/api/admin/fees",
            {**FEE_REPLACE, "commission": {"agent_share_of_fee": "1.50"}},
        ),
        (
            "/api/admin/fees",
            {**FEE_REPLACE, "fees": {"electricity": {"type": "fixed", "amount": 3.0}}},
        ),
        (
            "/api/admin/fees",
            {**FEE_REPLACE, "actor_id": str(uuid4())},
        ),
        (
            "/api/admin/fees/promotion",
            {"reason": "partial", "promotion": {"biller": "electroco"}},
        ),
        (
            "/api/admin/fees/promotion",
            {
                "reason": "reversed dates",
                "promotion": {
                    "biller": "electroco",
                    "start_date": "2026-12-31",
                    "end_date": "2026-12-01",
                },
            },
        ),
        (
            "/api/admin/fees/rules/electricity",
            {"reason": "negative", "rule": {"type": "fixed", "amount": "-1.00"}},
        ),
        (
            "/api/admin/fees/commission",
            {"reason": "too high", "agent_share_of_fee": "1.01"},
        ),
    ],
)
def test_invalid_fee_updates_return_422_without_writing(api_env, path, payload):
    response = api_env.client.put(
        path,
        headers=_headers(api_env.tokens["admin"]),
        json=payload,
    )
    assert response.status_code == 422, response.text

    with api_env.sessions() as session:
        assert session.scalar(select(func.count()).select_from(FeeConfig)) == 0
        assert session.scalar(select(func.count()).select_from(FeeConfigAudit)) == 0
        assert session.scalar(select(func.count()).select_from(AuditEntry)) == 0


def test_fee_validation_failure_rolls_back_prior_config(api_env):
    client = api_env.client
    headers = _headers(api_env.tokens["admin"])
    assert client.put("/api/admin/fees", headers=headers, json=FEE_REPLACE).status_code == 200

    invalid = client.put(
        "/api/admin/fees/commission",
        headers=headers,
        json={"reason": "bad rate", "agent_share_of_fee": "2.00"},
    )
    assert invalid.status_code == 422

    with api_env.sessions() as session:
        row = session.get(FeeConfig, 1)
        assert row is not None
        assert row.version == 1
        assert row.payload["commission"]["agent_share_of_fee"] == "0.40"
        assert session.scalar(select(func.count()).select_from(FeeConfigAudit)) == 1
        assert session.scalar(select(func.count()).select_from(AuditEntry)) == 1


def test_limits_reads_defaults_and_updates_individual_limits_with_shared_audit(api_env):
    client = api_env.client
    headers = _headers(api_env.tokens["admin"])

    initial = client.get("/api/admin/limits", headers=headers)
    assert initial.status_code == 200, initial.text
    initial_body = initial.json()
    assert initial_body["timezone"] == "Africa/Cairo"
    assert initial_body["limits"]["daily_payment_limit"] == {
        "basic": "5000.00",
        "verified": "30000.00",
    }
    assert initial_body["limits"]["single_payment"] == {"min": "5.00", "max": "10000.00"}
    assert initial_body["velocity"] == {
        "max_payments": 5,
        "window_seconds": 60,
        "block_minutes": 10,
    }

    daily = client.put(
        "/api/admin/limits/daily/basic",
        headers=headers,
        json={"reason": "  risk review  ", "amount": "4500.00"},
    )
    assert daily.status_code == 200, daily.text
    assert daily.json()["limits"]["daily_payment_limit"] == {
        "basic": "4500.00",
        "verified": "30000.00",
    }

    single = client.put(
        "/api/admin/limits/single-payment",
        headers=headers,
        json={"reason": "lower ceiling", "min": "10.00", "max": "8000.00"},
    )
    assert single.status_code == 200, single.text
    assert single.json()["limits"]["single_payment"] == {"min": "10.00", "max": "8000.00"}

    velocity = client.put(
        "/api/admin/limits/velocity",
        headers=headers,
        json={
            "reason": "tighten burst rule",
            "max_payments": 3,
            "window_seconds": 30,
            "block_minutes": 5,
        },
    )
    assert velocity.status_code == 200, velocity.text
    assert velocity.json()["velocity"] == {
        "max_payments": 3,
        "window_seconds": 30,
        "block_minutes": 5,
    }

    with api_env.sessions() as session:
        row = session.get(FraudConfig, 1)
        assert row is not None
        assert row.version == 3
        assert row.updated_by == api_env.admin_id
        rules = api_env.fraud_service.current(session)
        assert rules.limits.daily_payment_limit["basic"] == Decimal("4500.00")
        assert rules.limits.single_payment.max == Decimal("8000.00")
        assert rules.velocity.max_payments == 3

        audit = list(
            session.scalars(
                select(AuditEntry)
                .where(AuditEntry.action == "ADMIN_LIMIT_CHANGED")
                .order_by(AuditEntry.id)
            )
        )
        assert len(audit) == 3
        assert all(entry.actor_id == api_env.admin_id for entry in audit)
        assert all(entry.actor_role == "admin" for entry in audit)
        assert all(entry.object_type == "fraud_config" for entry in audit)
        assert audit[0].reason == "risk review"
        assert audit[0].details["version"] == 1
        assert audit[2].details["payload"]["fraud"]["velocity"]["max_payments"] == 3


def test_limits_replace_and_validation(api_env):
    client = api_env.client
    headers = _headers(api_env.tokens["admin"])

    replaced = client.put("/api/admin/limits", headers=headers, json=LIMITS_REPLACE)
    assert replaced.status_code == 200, replaced.text
    body = replaced.json()
    assert body["limits"]["daily_payment_limit"]["basic"] == "6000.00"
    assert body["limits"]["single_payment"]["min"] == "10.00"
    assert body["velocity"]["window_seconds"] == 45

    invalid_payloads = [
        {**LIMITS_REPLACE, "reason": "  "},
        {**LIMITS_REPLACE, "timezone": "Not/AZone"},
        {
            **LIMITS_REPLACE,
            "limits": {
                **LIMITS_REPLACE["limits"],
                "daily_payment_limit": {"basic": "40000.00", "verified": "10000.00"},
            },
        },
        {
            **LIMITS_REPLACE,
            "limits": {
                **LIMITS_REPLACE["limits"],
                "single_payment": {"min": "100.00", "max": "10.00"},
            },
        },
        {
            **LIMITS_REPLACE,
            "limits": {
                **LIMITS_REPLACE["limits"],
                "daily_payment_limit": {"basic": "1000.00"},
            },
        },
        {
            **LIMITS_REPLACE,
            "limits": {
                **LIMITS_REPLACE["limits"],
                "single_payment": {"min": 5.0, "max": "5000.00"},
            },
        },
        {**LIMITS_REPLACE, "extra": True},
    ]
    for payload in invalid_payloads:
        response = client.put("/api/admin/limits", headers=headers, json=payload)
        assert response.status_code == 422, (payload, response.text)

    bad_level = client.put(
        "/api/admin/limits/daily/gold",
        headers=headers,
        json={"reason": "bad level", "amount": "1000.00"},
    )
    assert bad_level.status_code == 422

    with api_env.sessions() as session:
        row = session.get(FraudConfig, 1)
        assert row is not None
        assert row.version == 1
        assert api_env.fraud_service.current(session).limits.daily_payment_limit[
            "basic"
        ] == Decimal("6000.00")
        assert session.scalar(select(func.count()).select_from(AuditEntry)) == 1


def test_admin_config_routes_report_503_when_services_are_unbound(api_env):
    auth = TokenAuth(SECRET, ttl_seconds=300)
    application = create_app(auth=auth)
    admin_token = auth.issue(uuid4(), "admin")

    def override():
        with api_env.sessions() as session:
            yield session

    application.dependency_overrides[get_session] = override
    with TestClient(application, raise_server_exceptions=False) as client:
        fees = client.get("/api/admin/fees", headers=_headers(admin_token))
        assert fees.status_code == 503
        assert fees.json() == {"detail": "fee configuration service is not configured"}
        limits = client.get("/api/admin/limits", headers=_headers(admin_token))
        assert limits.status_code == 503
        assert limits.json() == {"detail": "limit configuration service is not configured"}
