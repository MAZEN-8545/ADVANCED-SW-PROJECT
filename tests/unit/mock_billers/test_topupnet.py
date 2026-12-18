import asyncio
import csv
import io

import httpx
import pytest
import pytest_asyncio

from mock_billers.topupnet.main import create_app

HEADER = "biller_reference,paylink_reference,amount,status,paid_at"


def settlement_rows(response):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.text.splitlines()[0] == HEADER
    return list(csv.DictReader(io.StringIO(response.text)))


@pytest_asyncio.fixture
async def mock_env():
    callbacks = []

    async def collect_callback(url, body):
        callbacks.append((url, body.copy()))

    app = create_app(
        callback_delay=0,
        callback_sender=collect_callback,
    )

    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        yield client, callbacks


def recharge(
    reference="PL-T-1001",
    phone="01000000001",
    amount="100.00",
):
    return {
        "paylink_reference": reference,
        "phone_number": phone,
        "amount": amount,
        "currency": "EGP",
        "callback_url": "http://paylink/api/callbacks/topupnet",
    }


async def wait_for_callbacks():
    await asyncio.sleep(0.02)


@pytest.mark.asyncio
async def test_acceptance_then_success_callback(mock_env):
    client, callbacks = mock_env

    response = await client.post("/v1/recharges", json=recharge())

    assert response.status_code == 200
    assert response.json()["status"] == "ACCEPTED"

    await wait_for_callbacks()

    assert len(callbacks) == 1

    body = callbacks[0][1]
    assert body["status"] == "SUCCESS"
    assert body["paylink_reference"] == "PL-T-1001"
    assert body["biller_reference"] == "TOP-8001"
    assert "completed_at" in body


@pytest.mark.asyncio
async def test_failed_callback_for_special_phone(mock_env):
    client, callbacks = mock_env

    response = await client.post(
        "/v1/recharges",
        json=recharge(phone="01000000002"),
    )

    assert response.status_code == 200
    await wait_for_callbacks()

    body = callbacks[0][1]

    assert body["status"] == "FAILED"
    assert body["error_code"] == "TOPUP_FAILED"
    assert body["message"] == "The recharge could not be completed."


@pytest.mark.asyncio
async def test_same_reference_schedules_one_callback(mock_env):
    client, callbacks = mock_env
    payload = recharge()

    first = await client.post("/v1/recharges", json=payload)
    second = await client.post("/v1/recharges", json=payload)

    await wait_for_callbacks()

    assert first.json() == second.json()
    assert len(callbacks) == 1


@pytest.mark.asyncio
async def test_invalid_phone(mock_env):
    client, _ = mock_env

    response = await client.post(
        "/v1/recharges",
        json=recharge(phone="12345"),
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_PHONE"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "amount",
    ["0.00", "-1.00", "abc", "1.2"],
)
async def test_invalid_amount(mock_env, amount):
    client, _ = mock_env

    response = await client.post(
        "/v1/recharges",
        json=recharge(amount=amount),
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_AMOUNT"


@pytest.mark.asyncio
async def test_float_amount_rejected(mock_env):
    client, _ = mock_env
    payload = recharge()
    payload["amount"] = 100.00

    response = await client.post("/v1/recharges", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_AMOUNT"


@pytest.mark.asyncio
async def test_refuse_mode(mock_env):
    client, callbacks = mock_env

    await client.post(
        "/control/mode",
        json={
            "mode": "refuse",
            "value": "SERVICE_UNAVAILABLE",
        },
    )

    response = await client.post("/v1/recharges", json=recharge())

    await wait_for_callbacks()

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert callbacks == []


@pytest.mark.asyncio
async def test_slow_mode_delays_acceptance_only():
    callbacks = []

    async def collect_callback(url, body):
        callbacks.append((url, body.copy()))

    app = create_app(
        callback_delay=0,
        slow_delay=0.02,
        callback_sender=collect_callback,
    )

    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test",
    ) as client:
        await client.post(
            "/control/mode",
            json={"mode": "slow", "value": 12000},
        )

        response = await client.post(
            "/v1/recharges",
            json=recharge(),
        )

    assert response.status_code == 200
    assert response.json()["status"] == "ACCEPTED"

    await wait_for_callbacks()
    assert len(callbacks) == 1


@pytest.mark.asyncio
async def test_duplicate_callback_sends_identical_bodies(mock_env):
    client, callbacks = mock_env

    await client.post(
        "/control/mode",
        json={"mode": "duplicate_callback", "value": 2},
    )

    response = await client.post("/v1/recharges", json=recharge())

    assert response.status_code == 200

    await wait_for_callbacks()

    assert len(callbacks) == 2
    assert callbacks[0] == callbacks[1]


@pytest.mark.asyncio
async def test_unsupported_mode_returns_400(mock_env):
    client, _ = mock_env

    response = await client.post(
        "/control/mode",
        json={"mode": "unknown"},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_MODE"


@pytest.mark.asyncio
async def test_non_json_control_body_returns_400(mock_env):
    client, _ = mock_env

    response = await client.post(
        "/control/mode",
        content="mode=normal",
        headers={"Content-Type": "text/plain"},
    )

    assert response.status_code == 400


@pytest.mark.asyncio
async def test_reset_restores_normal_mode(mock_env):
    client, callbacks = mock_env

    await client.post(
        "/control/mode",
        json={
            "mode": "refuse",
            "value": "SERVICE_UNAVAILABLE",
        },
    )

    await client.post("/control/reset")

    response = await client.post("/v1/recharges", json=recharge())

    assert response.status_code == 200

    await wait_for_callbacks()
    assert len(callbacks) == 1


@pytest.mark.asyncio
async def test_settlement_csv_lists_accepted_recharge_once(mock_env):
    client, callbacks = mock_env
    payload = recharge(reference="PL-T-SETTLE-1")
    first = await client.post("/v1/recharges", json=payload)
    second = await client.post("/v1/recharges", json=payload)
    assert first.status_code == second.status_code == 200

    await wait_for_callbacks()
    rows = settlement_rows(await client.get("/settlements/latest"))
    assert len(rows) == 1
    assert rows[0]["biller_reference"] == first.json()["biller_reference"]
    assert rows[0]["paylink_reference"] == "PL-T-SETTLE-1"
    assert rows[0]["amount"] == "100.00"
    assert rows[0]["status"] == "SUCCESS"
    assert rows[0]["paid_at"].endswith("Z")
    assert rows[0]["paid_at"]


@pytest.mark.asyncio
async def test_settlement_csv_lists_failed_callback_result(mock_env):
    client, _callbacks = mock_env
    response = await client.post(
        "/v1/recharges",
        json=recharge(reference="PL-T-SETTLE-FAIL", phone="01000000002"),
    )
    assert response.status_code == 200

    rows = settlement_rows(await client.get("/settlements/latest"))
    assert rows == [
        {
            "biller_reference": response.json()["biller_reference"],
            "paylink_reference": "PL-T-SETTLE-FAIL",
            "amount": "100.00",
            "status": "FAILED",
            "paid_at": "",
        }
    ]


@pytest.mark.asyncio
async def test_settlement_mismatch_changes_csv_only_until_reset(mock_env):
    client, callbacks = mock_env
    payload = recharge(reference="PL-T-MISMATCH")
    first = await client.post("/v1/recharges", json=payload)
    assert first.status_code == 200

    configured = await client.post(
        "/control/mode",
        json={
            "mode": "settlement_mismatch",
            "value": {"paylink_reference": "PL-T-MISMATCH", "status": "FAILED"},
        },
    )
    assert configured.status_code == 200
    assert configured.json()["mode"] == "settlement_mismatch"

    rows = settlement_rows(await client.get("/settlements/latest"))
    assert rows[0]["status"] == "FAILED"
    assert rows[0]["biller_reference"] == first.json()["biller_reference"]

    replay = await client.post("/v1/recharges", json=payload)
    assert replay.status_code == 200
    assert replay.json() == first.json()

    assert (await client.post("/control/reset")).status_code == 200
    rows = settlement_rows(await client.get("/settlements/latest"))
    assert rows[0]["status"] == "SUCCESS"
    await wait_for_callbacks()
    assert len(callbacks) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "value",
    [
        None,
        "PL-T-1",
        {},
        {"paylink_reference": "", "status": "SUCCESS"},
        {"paylink_reference": "PL-T-1", "status": "PENDING"},
    ],
)
async def test_settlement_mismatch_rejects_invalid_value(mock_env, value):
    client, _callbacks = mock_env
    response = await client.post(
        "/control/mode",
        json={"mode": "settlement_mismatch", "value": value},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_MODE"
