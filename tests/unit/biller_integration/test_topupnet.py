import json

import httpx
import pytest
import pytest_asyncio

from app.biller_integration.adapters.topupnet import TopUpNetAdapter
from app.biller_integration.base import BillerRequest, BillerStatus
from mock_billers.topupnet.main import create_app


@pytest_asyncio.fixture
async def mock_env():
    async def callback_sender(url, body):
        pass

    app = create_app(
        callback_delay=0,
        slow_delay=0.1,
        callback_sender=callback_sender,
    )
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        yield client, transport


def make_request(
    payment_ref="PL-T-1001",
    phone="01000000001",
    callback_url="http://paylink.test/callback",
):
    return BillerRequest(
        payment_ref=payment_ref,
        customer_identifier=phone,
        amount=__import__("decimal").Decimal("100"),
        callback_url=callback_url,
    )


@pytest.mark.asyncio
async def test_accepted_returns_pending(mock_env):
    _, transport = mock_env
    adapter = TopUpNetAdapter("http://test", transport=transport)

    result = await adapter.pay(make_request())

    assert result.status == BillerStatus.PENDING
    assert result.payment_ref == "PL-T-1001"
    assert result.biller_ref == "TOP-8001"
    assert result.error_code is None


@pytest.mark.asyncio
async def test_invalid_phone_returns_failed(mock_env):
    _, transport = mock_env
    adapter = TopUpNetAdapter("http://test", transport=transport)

    result = await adapter.pay(make_request(phone="12345"))

    assert result.status == BillerStatus.FAILED
    assert result.error_code == "INVALID_PHONE"
    assert result.reason


@pytest.mark.asyncio
async def test_refuse_mode_returns_failed(mock_env):
    client, transport = mock_env
    await client.post(
        "/control/mode",
        json={"mode": "refuse", "value": "SERVICE_UNAVAILABLE"},
    )

    adapter = TopUpNetAdapter("http://test", transport=transport)
    result = await adapter.pay(make_request())

    assert result.status == BillerStatus.FAILED
    assert result.error_code == "SERVICE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_slow_mode_returns_unknown_and_retry_keeps_reference(mock_env):
    client, transport = mock_env
    await client.post(
        "/control/mode",
        json={"mode": "slow", "value": 12000},
    )

    adapter = TopUpNetAdapter(
        "http://test",
        timeout_s=0.01,
        transport=transport,
    )
    first = await adapter.pay(make_request())

    assert first.status == BillerStatus.UNKNOWN

    await client.post("/control/reset")

    retry_adapter = TopUpNetAdapter(
        "http://test",
        timeout_s=1.0,
        transport=transport,
    )
    retry = await retry_adapter.pay(make_request())

    assert retry.status == BillerStatus.PENDING
    assert retry.biller_ref == "TOP-8001"


@pytest.mark.asyncio
async def test_same_reference_returns_same_biller_reference(mock_env):
    _, transport = mock_env
    adapter = TopUpNetAdapter("http://test", transport=transport)

    first = await adapter.pay(make_request())
    second = await adapter.pay(make_request())

    assert first.status == BillerStatus.PENDING
    assert second.status == BillerStatus.PENDING
    assert first.biller_ref == second.biller_ref


@pytest.mark.asyncio
async def test_missing_callback_url_returns_failed_without_request():
    called = False

    async def handler(request):
        nonlocal called
        called = True
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(handler)
    adapter = TopUpNetAdapter("http://test", transport=transport)

    result = await adapter.pay(make_request(callback_url=None))

    assert result.status == BillerStatus.FAILED
    assert result.error_code == "MISSING_CALLBACK_URL"
    assert called is False


@pytest.mark.asyncio
async def test_configured_callback_url_is_sent_when_request_omits_it():
    seen = {}

    async def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "paylink_reference": "PL-T-1001",
                "biller_reference": "TOP-8001",
                "status": "ACCEPTED",
                "message": "Recharge request accepted.",
            },
        )

    transport = httpx.MockTransport(handler)
    adapter = TopUpNetAdapter(
        "http://test",
        transport=transport,
        callback_url="http://paylink.test/api/callbacks/topupnet",
    )
    result = await adapter.pay(make_request(callback_url=None))

    assert result.status == BillerStatus.PENDING
    assert seen["callback_url"] == "http://paylink.test/api/callbacks/topupnet"


@pytest.mark.asyncio
async def test_blank_request_callback_url_falls_back_to_configured_url():
    seen = {}

    async def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "paylink_reference": "PL-T-1001",
                "biller_reference": "TOP-8001",
                "status": "ACCEPTED",
                "message": "Recharge request accepted.",
            },
        )

    adapter = TopUpNetAdapter(
        "http://test",
        transport=httpx.MockTransport(handler),
        callback_url="http://paylink.test/api/callbacks/topupnet",
    )
    result = await adapter.pay(make_request(callback_url="   "))

    assert result.status == BillerStatus.PENDING
    assert seen["callback_url"] == "http://paylink.test/api/callbacks/topupnet"
