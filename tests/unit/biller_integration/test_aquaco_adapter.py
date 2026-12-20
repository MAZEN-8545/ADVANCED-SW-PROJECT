import uuid
import xml.etree.ElementTree as ET

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse

from app.biller_integration.adapters.aquaco import AquaCoAdapter
from app.biller_integration.base import BillerRequest, BillerStatus
from mock_billers.aquaco import main


class RecordingTransport(httpx.AsyncBaseTransport):
    """Record payment requests and forward them to the mock."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner
        self.payment_bodies: list[bytes] = []

    async def handle_async_request(
        self,
        request: httpx.Request,
    ) -> httpx.Response:
        content = await request.aread()

        if request.url.path == "/soap/payment":
            self.payment_bodies.append(content)

        forwarded = httpx.Request(
            request.method,
            request.url,
            headers=request.headers,
            content=content,
        )
        return await self.inner.handle_async_request(forwarded)

    async def aclose(self) -> None:
        pass


@pytest_asyncio.fixture
async def mock_env():
    app = main.create_app()
    transport = RecordingTransport(httpx.ASGITransport(app=app))

    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as control:
        await control.post("/control/reset")
        yield transport, control
        await control.post("/control/reset")


def make_request(
    meter: str = "87654321",
    amount: str = "240.00",
) -> BillerRequest:
    return BillerRequest(
        payment_ref=f"PL-A-{uuid.uuid4().hex[:12]}",
        customer_identifier=meter,
        amount=__import__("decimal").Decimal(amount),
    )


def make_adapter(
    transport: httpx.AsyncBaseTransport,
    timeout_s: float = 10.0,
) -> AquaCoAdapter:
    return AquaCoAdapter(
        base_url="http://test",
        timeout_s=timeout_s,
        transport=transport,
    )


@pytest.mark.asyncio
async def test_success(mock_env):
    transport, _ = mock_env
    result = await make_adapter(transport).pay(make_request())

    assert result.status == BillerStatus.SUCCESS
    assert result.biller_ref is not None


@pytest.mark.asyncio
async def test_amount_is_sent_with_two_decimals(mock_env):
    transport, _ = mock_env
    await make_adapter(transport).pay(make_request(amount="240"))

    root = ET.fromstring(transport.payment_bodies[-1])
    assert root.findtext("PaidValue") == "240.00"


@pytest.mark.asyncio
async def test_unknown_meter_returns_failed(mock_env):
    transport, _ = mock_env
    result = await make_adapter(transport).pay(make_request(meter="99999999"))

    assert result.status == BillerStatus.FAILED
    assert result.error_code == "WATER_METER_UNKNOWN"


@pytest.mark.asyncio
async def test_overpayment_returns_failed(mock_env):
    transport, _ = mock_env
    result = await make_adapter(transport).pay(make_request(amount="300.00"))

    assert result.status == BillerStatus.FAILED
    assert result.error_code == "WATER_AMOUNT_EXCEEDED"


@pytest.mark.asyncio
async def test_refuse_mode_returns_failed(mock_env):
    transport, control = mock_env
    await control.post(
        "/control/mode",
        json={"mode": "refuse", "value": "WATER_AMOUNT_EXCEEDED"},
    )

    result = await make_adapter(transport).pay(make_request())

    assert result.status == BillerStatus.FAILED
    assert result.error_code == "WATER_AMOUNT_EXCEEDED"


@pytest.mark.asyncio
async def test_slow_mode_returns_unknown(mock_env):
    transport, control = mock_env
    await control.post(
        "/control/mode",
        json={"mode": "slow", "value": 12000},
    )

    result = await make_adapter(transport, timeout_s=0.05).pay(make_request())

    assert result.status == BillerStatus.UNKNOWN
    assert result.reason == "biller timeout"


@pytest.mark.asyncio
async def test_retry_after_timeout_returns_original_result(mock_env):
    transport, control = mock_env
    request = make_request()

    await control.post(
        "/control/mode",
        json={"mode": "slow", "value": 12000},
    )

    first = await make_adapter(transport, timeout_s=0.05).pay(request)
    assert first.status == BillerStatus.UNKNOWN

    await control.post("/control/reset")

    second = await make_adapter(transport).pay(request)

    assert second.status == BillerStatus.SUCCESS
    assert second.payment_ref == request.payment_ref


@pytest.mark.asyncio
async def test_non_xml_response_returns_unknown():
    app = FastAPI()

    @app.post("/soap/payment")
    async def payment():
        return PlainTextResponse("Not XML")

    transport = httpx.ASGITransport(app=app)
    result = await make_adapter(transport).pay(make_request())

    assert result.status == BillerStatus.UNKNOWN
    assert result.reason == "Invalid AquaCo XML response."


@pytest.mark.asyncio
async def test_idempotent_same_reference_returns_original_success(mock_env):
    transport, _ = mock_env
    adapter = make_adapter(transport)
    request = make_request()

    first = await adapter.pay(request)
    second = await adapter.pay(request)

    assert first.status == second.status == BillerStatus.SUCCESS
    assert first.biller_ref is not None
    assert second.biller_ref == first.biller_ref


@pytest.mark.asyncio
async def test_already_paid_meter_returns_already_paid_error(mock_env):
    transport, _ = mock_env
    adapter = make_adapter(transport)

    first = await adapter.pay(make_request())
    assert first.status == BillerStatus.SUCCESS

    second = await adapter.pay(make_request())

    assert second.status == BillerStatus.FAILED
    assert second.error_code == "WATER_ALREADY_PAID"
    assert second.reason == "This water bill has already been paid."
