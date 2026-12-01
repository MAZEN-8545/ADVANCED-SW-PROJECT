import httpx
import pytest
import pytest_asyncio

from mock_billers.electroco import main


@pytest_asyncio.fixture
async def client():
    app = main.create_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as test_client:
        yield test_client


@pytest.mark.asyncio
async def test_success(client):
    response = await client.post(
        "/v1/payments",
        json={
            "paylink_reference": "PAY-E-SUCCESS-001",
            "meter_number": "12345678",
            "amount": "350.00",
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "SUCCESS"
    assert response.json()["amount"] == "350.00"
    assert response.json()["currency"] == "EGP"
    assert response.json()["biller_reference"].startswith("ECO-")


@pytest.mark.asyncio
async def test_same_reference_replay(client):
    payload = {
        "paylink_reference": "PAY-E-REPLAY-002",
        "meter_number": "12345678",
        "amount": "350.00",
    }

    first = await client.post("/v1/payments", json=payload)
    second = await client.post("/v1/payments", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json() == first.json()


@pytest.mark.asyncio
async def test_unknown_meter(client):
    response = await client.post(
        "/v1/payments",
        json={
            "paylink_reference": "PAY-E-UNKNOWN-003",
            "meter_number": "99999999",
            "amount": "350.00",
        },
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "METER_NOT_FOUND"


@pytest.mark.asyncio
async def test_amount_mismatch(client):
    response = await client.post(
        "/v1/payments",
        json={
            "paylink_reference": "PAY-E-MISMATCH-004",
            "meter_number": "12345678",
            "amount": "349.99",
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "AMOUNT_MISMATCH"


@pytest.mark.asyncio
async def test_float_amount_rejected(client):
    response = await client.post(
        "/v1/payments",
        json={
            "paylink_reference": "PAY-E-FLOAT-005",
            "meter_number": "12345678",
            "amount": 350.00,
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "AMOUNT_MISMATCH"


@pytest.mark.asyncio
async def test_refuse_mode(client):
    control = await client.post(
        "/control/mode",
        json={"mode": "refuse", "value": "SERVICE_UNAVAILABLE"},
    )
    assert control.status_code == 200

    response = await client.post(
        "/v1/payments",
        json={
            "paylink_reference": "PAY-E-REFUSE-006",
            "meter_number": "12345678",
            "amount": "350.00",
        },
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_unsupported_mode_and_invalid_value(client):
    unsupported = await client.post(
        "/control/mode",
        json={"mode": "turbo"},
    )
    invalid_value = await client.post(
        "/control/mode",
        json={"mode": "slow", "value": 5000},
    )

    assert unsupported.status_code == 400
    assert invalid_value.status_code == 400


@pytest.mark.asyncio
async def test_slow_mode_and_special_meter(client, monkeypatch):
    delays = []

    async def fake_sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(main.asyncio, "sleep", fake_sleep)

    control = await client.post(
        "/control/mode",
        json={"mode": "slow", "value": 12000},
    )
    assert control.status_code == 200

    payment = await client.post(
        "/v1/payments",
        json={
            "paylink_reference": "PAY-E-SLOW-008",
            "meter_number": "12345678",
            "amount": "350.00",
        },
    )
    assert payment.status_code == 200
    assert delays == [12]

    await client.post("/control/reset")

    special_meter = await client.get(
        "/v1/inquiries/00000012",
        params={"paylink_reference": "PAY-E-SPECIAL-009"},
    )

    assert special_meter.status_code == 404
    assert delays == [12, 12]
