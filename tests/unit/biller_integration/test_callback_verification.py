import json
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.biller_integration.callbacks import record_callback, sign_callback
from app.biller_integration.gateway import BillerGateway
from app.biller_integration.models import BillerCallback
from app.main import create_app

SECRET = "topupnet-callback-test-secret"


class StubService:
    def __init__(self, sessions, gateway):
        self.sessions = sessions
        self.ports = SimpleNamespace(billers=gateway, auth=None)
        self.processed = []

    def process_callback(self, reference, biller_code, result, payload):
        self.processed.append((reference, biller_code, result, payload))
        with self.sessions.begin() as session:
            record = record_callback(
                session,
                biller_code=biller_code,
                external_ref=result.biller_ref or "",
                paylink_reference=reference,
                status=result.status.value,
                payload=payload,
            )
        return "APPLIED" if record.inserted else "DUPLICATE_IGNORED"


@pytest.fixture
def callback_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    BillerCallback.__table__.create(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    gateway = BillerGateway(
        {
            "billers": {
                "TOPUPNET": {
                    "base_url": "http://topupnet.test",
                    "callback_secret": SECRET,
                }
            }
        },
        environ={},
    )
    service = StubService(sessions, gateway)
    app = create_app(service)
    try:
        yield engine, sessions, service, app
    finally:
        engine.dispose()


def callback_body(reference="ref-1", biller_reference="TOP-8001"):
    return json.dumps(
        {
            "paylink_reference": reference,
            "biller_reference": biller_reference,
            "status": "SUCCESS",
        },
        separators=(",", ":"),
    ).encode("utf-8")


def row_count(engine):
    with engine.connect() as connection:
        return connection.scalar(select(func.count()).select_from(BillerCallback))


@pytest.mark.asyncio
async def test_callback_endpoint_rejects_bad_signature_without_inserting(callback_env):
    engine, _sessions, service, app = callback_env
    body = callback_body()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://paylink.test",
    ) as client:
        response = await client.post(
            "/api/callbacks/topupnet",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Callback-Signature": sign_callback("wrong-secret", body),
            },
        )

    assert response.status_code == 401
    assert row_count(engine) == 0
    assert service.processed == []


@pytest.mark.asyncio
async def test_callback_endpoint_accepts_valid_signature_and_dedupes(callback_env):
    engine, sessions, service, app = callback_env
    body = callback_body()
    headers = {
        "Content-Type": "application/json",
        "X-Callback-Signature": sign_callback(SECRET, body),
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://paylink.test",
    ) as client:
        first = await client.post("/api/callbacks/topupnet", content=body, headers=headers)
        second = await client.post("/api/callbacks/topupnet", content=body, headers=headers)

    assert first.status_code == 200
    assert first.json() == {"result": "APPLIED"}
    assert second.status_code == 200
    assert second.json() == {"result": "DUPLICATE_IGNORED"}
    assert row_count(engine) == 1
    assert len(service.processed) == 2
    with sessions() as session:
        row = session.scalar(select(BillerCallback))
        assert row.payload["biller_reference"] == "TOP-8001"


@pytest.mark.asyncio
async def test_callback_endpoint_missing_signature_returns_401_without_inserting(callback_env):
    engine, _sessions, _service, app = callback_env
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://paylink.test",
    ) as client:
        response = await client.post(
            "/api/callbacks/topupnet",
            content=callback_body(),
            headers={"Content-Type": "application/json"},
        )

    assert response.status_code == 401
    assert row_count(engine) == 0
