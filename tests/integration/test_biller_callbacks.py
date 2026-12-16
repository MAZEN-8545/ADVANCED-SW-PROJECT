"""PostgreSQL tests for TopUpNet callback deduplication."""

import logging
import os
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.biller_integration import callbacks as callbacks_module
from app.biller_integration.models import BillerCallback
from app.main import create_app
from app.shared.db import Base, get_session


@pytest.fixture
def pg_env():
    database_url = os.getenv("PAYLINK_TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set PAYLINK_TEST_DATABASE_URL to run PostgreSQL callback tests")
    schema = f"callback_test_{uuid4().hex}"
    admin = create_engine(database_url)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(database_url, connect_args={"options": f"-csearch_path={schema}"})
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    try:
        Base.metadata.create_all(engine)
        yield engine, sessions
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.fixture
def callback_client(pg_env):
    _, sessions = pg_env
    app = create_app()

    def override():
        with sessions() as session:
            yield session

    app.dependency_overrides[get_session] = override
    return AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://paylink.test",
    )


def payload(reference="PL-T-1001", status="SUCCESS"):
    return {
        "paylink_reference": reference,
        "biller_reference": "TOP-8001",
        "status": status,
        "completed_at": "2026-12-16T12:00:00Z",
    }


def count(engine, model=BillerCallback):
    with engine.connect() as connection:
        return connection.scalar(select(func.count()).select_from(model))


@pytest.mark.asyncio
async def test_first_callback_is_applied_once(pg_env, callback_client, monkeypatch):
    engine, _ = pg_env
    applied = []

    def apply(session, *, payment_ref, success, biller_ref, error_code, reason):
        applied.append(
            {
                "payment_ref": payment_ref,
                "success": success,
                "biller_ref": biller_ref,
                "error_code": error_code,
                "reason": reason,
            }
        )
        return True

    monkeypatch.setattr(callbacks_module, "apply_biller_result", apply)
    async with callback_client as client:
        response = await client.post("/api/callbacks/topupnet", json=payload())

    assert response.json() == {"result": "APPLIED"}
    assert len(applied) == 1
    assert applied[0]["payment_ref"] == "PL-T-1001"
    assert applied[0]["success"] is True
    assert applied[0]["biller_ref"] == "TOP-8001"
    assert count(engine) == 1


@pytest.mark.asyncio
async def test_duplicate_is_ignored_logged_and_counted(
    pg_env, callback_client, monkeypatch, caplog
):
    engine, sessions = pg_env
    applied = []

    def apply(session, **_kwargs):
        applied.append(_kwargs)
        return True

    monkeypatch.setattr(callbacks_module, "apply_biller_result", apply)
    async with callback_client as client:
        await client.post("/api/callbacks/topupnet", json=payload())
        with caplog.at_level(logging.INFO):
            second = await client.post("/api/callbacks/topupnet", json=payload())

    assert second.json() == {"result": "DUPLICATE_IGNORED"}
    assert len(applied) == 1
    assert "Duplicate callback ignored" in caplog.text
    with sessions() as session:
        row = session.scalar(select(BillerCallback))
        assert row.duplicate_count == 1
    assert count(engine) == 1


@pytest.mark.asyncio
async def test_conflicting_status_is_not_applied(pg_env, callback_client, monkeypatch, caplog):
    engine, _ = pg_env
    applied = []

    def apply(session, **_kwargs):
        applied.append(_kwargs)
        return True

    monkeypatch.setattr(callbacks_module, "apply_biller_result", apply)
    async with callback_client as client:
        await client.post("/api/callbacks/topupnet", json=payload(status="SUCCESS"))
        with caplog.at_level(logging.ERROR):
            conflict = await client.post("/api/callbacks/topupnet", json=payload(status="FAILED"))

    assert conflict.json() == {"result": "DUPLICATE_IGNORED"}
    assert len(applied) == 1
    assert applied[0]["success"] is True
    assert "Conflicting callback status" in caplog.text
    assert count(engine) == 1


@pytest.mark.asyncio
async def test_unknown_payment_is_recorded(pg_env, callback_client, monkeypatch, caplog):
    engine, _ = pg_env
    monkeypatch.setattr(callbacks_module, "apply_biller_result", lambda session, **kwargs: False)
    async with callback_client as client:
        with caplog.at_level(logging.WARNING):
            response = await client.post("/api/callbacks/topupnet", json=payload())

    assert response.json() == {"result": "RECORDED_PAYMENT_NOT_FOUND"}
    assert "Callback payment not found" in caplog.text
    assert count(engine) == 1


@pytest.mark.asyncio
async def test_invalid_status_returns_422(callback_client):
    async with callback_client as client:
        response = await client.post(
            "/api/callbacks/topupnet",
            json=payload(status="PENDING"),
        )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_failure_inside_apply_rolls_back_insert(pg_env, callback_client, monkeypatch):
    engine, _ = pg_env

    def boom(session, **kwargs):
        raise RuntimeError("owner unavailable")

    monkeypatch.setattr(callbacks_module, "apply_biller_result", boom)
    async with callback_client as client:
        response = await client.post("/api/callbacks/topupnet", json=payload())

    assert response.status_code == 500
    assert count(engine) == 0
