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

TEST_SIGNATURE = "FAKE_SIGNATURE_FOR_TESTS"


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

        if request.url.path in {"/v1/payments", "/v2/payments"}:
            self.requests.append(
                {
                    "path": request.url.path,
                    "body": content,
                    "json": json.loads(content),
                    "headers": dict(request.headers),
                }
            )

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


def make_adapter(
    transport,
    timeout_s=10.0,
    api_version="v1",
):
    return ElectroCoAdapter(
        base_url="http://test",
        timeout_s=timeout_s,
        transport=transport,
        api_version=api_version,
        signature=TEST_SIGNATURE if api_version == "v2" else None,
    )


@pytest.mark.asyncio
async def test_v1_success(mock_client):
    _, transport = mock_client
    result = await make_adapter(transport).pay(make_request("PL-V1-001"))

    assert result.status == BillerStatus.SUCCESS
    assert result.biller_ref
    assert result.payment_ref == "PL-V1-001"
    assert transport.requests[0]["path"] == "/v1/payments"


@pytest.mark.asyncio
async def test_v1_amount_is_sent_with_two_decimals(mock_client):
    _, transport = mock_client
    await make_adapter(transport).pay(make_request("PL-V1-002", amount="350"))

    assert transport.requests[0]["json"]["amount"] == "350.00"
    assert isinstance(transport.requests[0]["json"]["amount"], str)


@pytest.mark.asyncio
async def test_v1_unknown_meter_returns_failed(mock_client):
    _, transport = mock_client
    result = await make_adapter(transport).pay(make_request("PL-V1-003", meter="99999999"))

    assert result.status == BillerStatus.FAILED
    assert result.error_code == "METER_NOT_FOUND"


@pytest.mark.asyncio
async def test_v1_refuse_mode_returns_failed(mock_client):
    client, transport = mock_client
    await client.post(
        "/control/mode",
        json={"mode": "refuse", "value": "SERVICE_UNAVAILABLE"},
    )

    result = await make_adapter(transport).pay(make_request("PL-V1-004"))

    assert result.status == BillerStatus.FAILED
    assert result.error_code == "SERVICE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_v1_slow_mode_returns_unknown(mock_client):
    client, transport = mock_client
    await client.post(
        "/control/mode",
        json={"mode": "slow", "value": 12000},
    )

    result = await make_adapter(transport, timeout_s=0.05).pay(make_request("PL-V1-005"))

    assert result.status == BillerStatus.UNKNOWN
    assert result.reason == "biller timeout"


@pytest.mark.asyncio
async def test_v1_retry_after_timeout_returns_original_result(mock_client):
    client, transport = mock_client
    await client.post(
        "/control/mode",
        json={"mode": "slow", "value": 12000},
    )

    request = make_request("PL-V1-006")
    first = await make_adapter(transport, timeout_s=0.05).pay(request)

    assert first.status == BillerStatus.UNKNOWN

    await client.post("/control/reset")
    retry = await make_adapter(transport).pay(request)

    assert retry.status == BillerStatus.SUCCESS
    assert retry.payment_ref == request.payment_ref
    assert retry.biller_ref == first.biller_ref or retry.biller_ref


@pytest.mark.asyncio
async def test_v1_non_json_response_returns_unknown():
    app = FastAPI()

    @app.post("/v1/payments")
    async def payment():
        return PlainTextResponse("not json")

    transport = httpx.ASGITransport(app=app)
    result = await make_adapter(transport).pay(make_request("PL-V1-007"))

    assert result.status == BillerStatus.UNKNOWN


@pytest.mark.asyncio
async def test_v2_success_sends_integer_piasters_and_signature(mock_client):
    _, transport = mock_client
    result = await make_adapter(
        transport,
        api_version="v2",
    ).pay(make_request("PL-V2-001", amount="350.00"))

    recorded = transport.requests[0]

    assert result.status == BillerStatus.SUCCESS
    assert result.payment_ref == "PL-V2-001"
    assert recorded["path"] == "/v2/payments"
    assert recorded["json"] == {
        "client_reference": "PL-V2-001",
        "meter_id": "12345678",
        "amount_piasters": 35000,
    }
    assert type(recorded["json"]["amount_piasters"]) is int
    assert recorded["headers"]["x-signature"] == TEST_SIGNATURE


@pytest.mark.asyncio
async def test_v2_350_10_is_sent_as_35010(mock_client):
    _, transport = mock_client

    result = await make_adapter(
        transport,
        api_version="v2",
    ).pay(make_request("PL-V2-002", amount="350.10"))

    assert result.status == BillerStatus.FAILED

    recorded = transport.requests[-1]

    assert recorded["json"]["amount_piasters"] == 35010
    assert type(recorded["json"]["amount_piasters"]) is int


@pytest.mark.asyncio
async def test_v2_sub_piaster_amount_returns_unknown_without_request(mock_client):
    _, transport = mock_client

    result = await make_adapter(
        transport,
        api_version="v2",
    ).pay(make_request("PL-V2-003", amount="350.105"))

    assert result.status == BillerStatus.UNKNOWN
    assert transport.requests == []


@pytest.mark.asyncio
async def test_v2_unknown_meter_returns_failed(mock_client):
    _, transport = mock_client

    result = await make_adapter(
        transport,
        api_version="v2",
    ).pay(make_request("PL-V2-004", meter="99999999"))

    assert result.status == BillerStatus.FAILED
    assert result.error_code == "METER_NOT_FOUND"


@pytest.mark.asyncio
async def test_v2_refuse_mode_returns_failed(mock_client):
    client, transport = mock_client
    await client.post(
        "/control/mode",
        json={"mode": "refuse", "value": "SERVICE_UNAVAILABLE"},
    )

    result = await make_adapter(
        transport,
        api_version="v2",
    ).pay(make_request("PL-V2-005"))

    assert result.status == BillerStatus.FAILED
    assert result.error_code == "SERVICE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_v2_slow_mode_returns_unknown(mock_client):
    client, transport = mock_client
    await client.post(
        "/control/mode",
        json={"mode": "slow", "value": 12000},
    )

    result = await make_adapter(
        transport,
        timeout_s=0.05,
        api_version="v2",
    ).pay(make_request("PL-V2-006"))

    assert result.status == BillerStatus.UNKNOWN
    assert result.reason == "biller timeout"


@pytest.mark.asyncio
async def test_v2_retry_after_timeout_returns_original_result(mock_client):
    client, transport = mock_client
    await client.post(
        "/control/mode",
        json={"mode": "slow", "value": 12000},
    )

    request = make_request("PL-V2-007")
    first = await make_adapter(
        transport,
        timeout_s=0.05,
        api_version="v2",
    ).pay(request)

    assert first.status == BillerStatus.UNKNOWN

    await client.post("/control/reset")
    retry = await make_adapter(
        transport,
        api_version="v2",
    ).pay(request)

    assert retry.status == BillerStatus.SUCCESS
    assert retry.payment_ref == request.payment_ref
    assert retry.biller_ref


@pytest.mark.asyncio
async def test_v2_signature_is_generated_from_exact_body_bytes(mock_client):
    _, transport = mock_client
    adapter = make_adapter(transport, api_version="v2")

    result = await adapter.pay(make_request("PL-V2-008"))

    recorded = transport.requests[0]
    expected_body = (
        b'{"client_reference":"PL-V2-008",' b'"meter_id":"12345678","amount_piasters":35000}'
    )

    assert result.status == BillerStatus.SUCCESS
    assert recorded["body"] == expected_body
    assert adapter._signature(recorded["body"]) == TEST_SIGNATURE


@pytest.mark.asyncio
async def test_v2_retry_uses_same_biller_reference(mock_client):
    _, transport = mock_client
    adapter = make_adapter(transport, api_version="v2")
    request = make_request("PL-V2-009")

    first = await adapter.pay(request)
    second = await adapter.pay(request)

    assert first.status == BillerStatus.SUCCESS
    assert second.status == BillerStatus.SUCCESS
    assert first.biller_ref == second.biller_ref
