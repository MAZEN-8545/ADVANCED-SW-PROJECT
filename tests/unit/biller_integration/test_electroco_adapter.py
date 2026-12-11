import json
from decimal import Decimal

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse

from app.biller_integration.adapters.electroco import ElectroCoAdapter
from app.biller_integration.base import BillerRequest, BillerStatus
from mock_billers.electroco import main


class RecordingTransport(httpx.AsyncBaseTransport):
    """Record payment requests and forward them to the mock."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner
        self.requests: list[dict] = []

    async def handle_async_request(
        self,
        request: httpx.Request,
    ) -> httpx.Response:
        content = await request.aread()

        # Record only payment requests.
        if request.url.path == "/v1/payments":
            self.requests.append(json.loads(content))

        forwarded = httpx.Request(
            method=request.method,
            url=request.url,
            headers=request.headers,
            content=content,
        )

        return await self.inner.handle_async_request(forwarded)

    async def aclose(self) -> None:
        await self.inner.aclose()


@pytest_asyncio.fixture
async def mock_client():
    app = main.create_app()
    inner_transport = httpx.ASGITransport(app=app)
    transport = RecordingTransport(inner_transport)

    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        await client.post("/control/reset")
        yield client, transport

        await client.post("/control/reset")


def make_request(reference, meter="12345678", amount="350.00"):
    return BillerRequest(
        payment_ref=reference,
        customer_identifier=meter,
        amount=Decimal(amount),
    )


def make_adapter(transport, timeout_s=10.0):
    return ElectroCoAdapter(
        base_url="http://test",
        timeout_s=timeout_s,
        transport=transport,
    )


@pytest.mark.asyncio
async def test_success(mock_client):
    _, transport = mock_client
    adapter = make_adapter(transport)

    result = await adapter.pay(make_request("PL-TEST-001"))

    assert result.status == BillerStatus.SUCCESS
    assert result.biller_ref
    assert result.payment_ref == "PL-TEST-001"


@pytest.mark.asyncio
async def test_amount_is_sent_with_two_decimals(mock_client):
    _, transport = mock_client
    adapter = make_adapter(transport)

    await adapter.pay(make_request("PL-TEST-002", amount="350"))

    assert transport.requests[0]["amount"] == "350.00"
    assert isinstance(transport.requests[0]["amount"], str)


@pytest.mark.asyncio
async def test_unknown_meter_returns_failed(mock_client):
    _, transport = mock_client
    adapter = make_adapter(transport)

    result = await adapter.pay(make_request("PL-TEST-003", meter="99999999"))

    assert result.status == BillerStatus.FAILED
    assert result.error_code == "METER_NOT_FOUND"
    assert result.reason


@pytest.mark.asyncio
async def test_refuse_mode_returns_failed(mock_client):
    client, transport = mock_client
    await client.post(
        "/control/mode",
        json={"mode": "refuse", "value": "SERVICE_UNAVAILABLE"},
    )

    adapter = make_adapter(transport)
    result = await adapter.pay(make_request("PL-TEST-004"))

    assert result.status == BillerStatus.FAILED
    assert result.error_code == "SERVICE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_slow_mode_returns_unknown(mock_client):
    client, transport = mock_client
    await client.post(
        "/control/mode",
        json={"mode": "slow", "value": 12000},
    )

    adapter = make_adapter(transport, timeout_s=0.05)
    result = await adapter.pay(make_request("PL-TEST-005"))

    assert result.status == BillerStatus.UNKNOWN
    assert result.reason == "biller timeout"


@pytest.mark.asyncio
async def test_retry_after_timeout_returns_original_result(mock_client):
    client, transport = mock_client
    await client.post(
        "/control/mode",
        json={"mode": "slow", "value": 12000},
    )

    adapter = make_adapter(transport, timeout_s=0.05)
    request = make_request("PL-TEST-006")

    first_result = await adapter.pay(request)
    assert first_result.status == BillerStatus.UNKNOWN

    await client.post("/control/reset")

    retry_result = await make_adapter(transport).pay(request)

    assert retry_result.status == BillerStatus.SUCCESS
    assert retry_result.payment_ref == request.payment_ref
    assert retry_result.biller_ref


@pytest.mark.asyncio
async def test_non_json_response_returns_unknown():
    app = FastAPI()

    @app.post("/v1/payments")
    async def payment():
        return PlainTextResponse("not json")

    transport = httpx.ASGITransport(app=app)
    adapter = make_adapter(transport)

    result = await adapter.pay(make_request("PL-TEST-007"))

    assert result.status == BillerStatus.UNKNOWN
    assert result.reason
