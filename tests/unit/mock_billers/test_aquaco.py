from xml.etree import ElementTree as ET

import httpx
import pytest
import pytest_asyncio

from mock_billers.aquaco import main


@pytest_asyncio.fixture
async def client():
    app = main.create_app(normal_delay=0)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as test_client:
        yield test_client


def payment_xml(reference, meter="87654321", amount="240.00"):
    return f"""
    <PaymentRequest>
        <PayLinkReference>{reference}</PayLinkReference>
        <WaterMeterNo>{meter}</WaterMeterNo>
        <PaidValue>{amount}</PaidValue>
    </PaymentRequest>
    """


def get_field(response, field):
    return ET.fromstring(response.content).findtext(field)


@pytest.mark.asyncio
async def test_payment_success(client):
    response = await client.post(
        "/soap/payment",
        content=payment_xml("PAY-A-SUCCESS-001"),
    )

    assert response.status_code == 200
    assert get_field(response, "Result") == "SUCCESS"
    assert get_field(response, "PaidValue") == "240.00"
    assert get_field(response, "Currency") == "EGP"
    assert get_field(response, "BillerReference").startswith("AQU-")


@pytest.mark.asyncio
async def test_same_reference_replay(client):
    payload = payment_xml("PAY-A-REPLAY-002")

    first = await client.post("/soap/payment", content=payload)
    second = await client.post("/soap/payment", content=payload)

    assert first.status_code == second.status_code == 200
    assert first.content == second.content


@pytest.mark.asyncio
async def test_overpayment_refused(client):
    response = await client.post(
        "/soap/payment",
        content=payment_xml("PAY-A-OVER-003", amount="240.01"),
    )

    assert response.status_code == 422
    assert get_field(response, "Result") == "FAILED"
    assert get_field(response, "ErrorCode") == "WATER_AMOUNT_EXCEEDED"


@pytest.mark.asyncio
async def test_underpayment_accepted(client):
    response = await client.post(
        "/soap/payment",
        content=payment_xml("PAY-A-UNDER-004", amount="100.00"),
    )

    assert response.status_code == 200
    assert get_field(response, "Result") == "SUCCESS"
    assert get_field(response, "PaidValue") == "100.00"


@pytest.mark.asyncio
async def test_unknown_meter(client):
    response = await client.post(
        "/soap/payment",
        content=payment_xml("PAY-A-UNKNOWN-005", meter="99999999"),
    )

    assert response.status_code == 404
    assert get_field(response, "ErrorCode") == "WATER_METER_UNKNOWN"


@pytest.mark.asyncio
async def test_malformed_xml(client):
    response = await client.post(
        "/soap/payment",
        content="<PaymentRequest><PayLinkReference>broken",
    )

    assert response.status_code == 400
    assert get_field(response, "ErrorCode") == "INVALID_XML"


@pytest.mark.asyncio
async def test_refuse_mode(client):
    control = await client.post(
        "/control/mode",
        json={"mode": "refuse", "value": "WATER_SYSTEM_ERROR"},
    )
    assert control.status_code == 200

    response = await client.post(
        "/soap/payment",
        content=payment_xml("PAY-A-REFUSE-007"),
    )

    assert response.status_code == 503
    assert get_field(response, "ErrorCode") == "WATER_SYSTEM_ERROR"


@pytest.mark.asyncio
async def test_slow_mode(client, monkeypatch):
    delays = []

    async def fake_sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(main.asyncio, "sleep", fake_sleep)

    control = await client.post(
        "/control/mode",
        json={"mode": "slow", "value": 12000},
    )
    assert control.status_code == 200

    response = await client.post(
        "/soap/payment",
        content=payment_xml("PAY-A-SLOW-008"),
    )

    assert response.status_code == 200
    assert get_field(response, "Result") == "SUCCESS"
    assert delays == [12]
