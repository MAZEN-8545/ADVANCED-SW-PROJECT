import csv
import io

import httpx
import pytest
import pytest_asyncio

from mock_billers.electroco import main

SIGNATURE = "FAKE_SIGNATURE_FOR_TESTS"
HEADER = "biller_reference,paylink_reference,amount,status,paid_at"


def settlement_rows(response):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.text.splitlines()[0] == HEADER
    return list(csv.DictReader(io.StringIO(response.text)))


@pytest_asyncio.fixture
async def client():
    app = main.create_app()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as test_client:
        await test_client.post("/control/reset")
        yield test_client
        await test_client.post("/control/reset")


def v2_payload(reference="PAY-E-V2-001", amount=35000):
    return {
        "client_reference": reference,
        "meter_id": "12345678",
        "amount_piasters": amount,
    }


def v2_headers():
    return {"X-Signature": SIGNATURE}


@pytest.mark.asyncio
async def test_v2_success(client):
    response = await client.post(
        "/v2/payments",
        json=v2_payload(),
        headers=v2_headers(),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "SUCCESS"
    assert response.json()["biller_reference"].startswith("ECO-")


@pytest.mark.asyncio
async def test_v2_missing_signature_returns_401(client):
    response = await client.post(
        "/v2/payments",
        json=v2_payload("PAY-E-V2-NO-SIGNATURE"),
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_SIGNATURE"


@pytest.mark.asyncio
async def test_v2_empty_signature_returns_401(client):
    response = await client.post(
        "/v2/payments",
        json=v2_payload("PAY-E-V2-EMPTY-SIGNATURE"),
        headers={"X-Signature": ""},
    )

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_SIGNATURE"


@pytest.mark.asyncio
async def test_v2_float_amount_is_rejected(client):
    response = await client.post(
        "/v2/payments",
        json=v2_payload("PAY-E-V2-FLOAT", 35000.0),
        headers=v2_headers(),
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "AMOUNT_MISMATCH"


@pytest.mark.asyncio
async def test_v2_string_amount_is_rejected(client):
    response = await client.post(
        "/v2/payments",
        json=v2_payload("PAY-E-V2-STRING", "35000"),
        headers=v2_headers(),
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "AMOUNT_MISMATCH"


@pytest.mark.asyncio
async def test_v2_boolean_amount_is_rejected(client):
    response = await client.post(
        "/v2/payments",
        json=v2_payload("PAY-E-V2-BOOL", True),
        headers=v2_headers(),
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "AMOUNT_MISMATCH"


@pytest.mark.asyncio
async def test_v2_wrong_amount_returns_failed(client):
    response = await client.post(
        "/v2/payments",
        json=v2_payload("PAY-E-V2-WRONG-AMOUNT", 34999),
        headers=v2_headers(),
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "AMOUNT_MISMATCH"


@pytest.mark.asyncio
async def test_v2_same_reference_replays_original_result(client):
    payload = v2_payload("PAY-E-V2-REPLAY")

    first = await client.post(
        "/v2/payments",
        json=payload,
        headers=v2_headers(),
    )
    second = await client.post(
        "/v2/payments",
        json=payload,
        headers=v2_headers(),
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json() == first.json()


@pytest.mark.asyncio
async def test_v2_missing_signature_is_rejected_even_on_retry(client):
    payload = v2_payload("PAY-E-V2-SIGNATURE-RETRY")

    first = await client.post(
        "/v2/payments",
        json=payload,
        headers=v2_headers(),
    )
    second = await client.post(
        "/v2/payments",
        json=payload,
    )

    assert first.status_code == 200
    assert second.status_code == 401
    assert second.json()["error"]["code"] == "INVALID_SIGNATURE"


@pytest.mark.asyncio
async def test_v2_unknown_meter(client):
    payload = v2_payload("PAY-E-V2-UNKNOWN")
    payload["meter_id"] = "99999999"

    response = await client.post(
        "/v2/payments",
        json=payload,
        headers=v2_headers(),
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "METER_NOT_FOUND"


@pytest.mark.asyncio
async def test_v2_refuse_mode(client):
    await client.post(
        "/control/mode",
        json={"mode": "refuse", "value": "SERVICE_UNAVAILABLE"},
    )

    response = await client.post(
        "/v2/payments",
        json=v2_payload("PAY-E-V2-REFUSE"),
        headers=v2_headers(),
    )

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"


@pytest.mark.asyncio
async def test_control_meters_adds_bulk_meters_for_load_tests(client):
    response = await client.post(
        "/control/meters",
        json={"start": 20000000, "count": 3, "customer_name": "Load Test"},
    )
    assert response.status_code == 200
    assert response.json() == {
        "added": 3,
        "start": "20000000",
        "end": "20000002",
    }

    inquiry = await client.get("/v1/inquiries/20000002")
    assert inquiry.status_code == 200
    assert inquiry.json()["customer_name"] == "Load Test"
    assert inquiry.json()["bill_amount"] == "350.00"

    payload = {
        "client_reference": "PAY-E-V2-LOAD-1",
        "meter_id": "20000001",
        "amount_piasters": 35000,
    }
    first = await client.post("/v2/payments", json=payload, headers=v2_headers())
    second = await client.post("/v2/payments", json=payload, headers=v2_headers())
    assert first.status_code == 200
    assert second.json() == first.json()
    assert first.json()["biller_reference"].startswith("ECO-")


@pytest.mark.asyncio
async def test_control_meters_reports_only_new_meters(client):
    first = await client.post("/control/meters", json={"start": 30000000, "count": 2})
    again = await client.post("/control/meters", json={"start": 30000000, "count": 2})
    overlapping = await client.post("/control/meters", json={"start": 29999999, "count": 2})

    assert first.json()["added"] == 2
    assert again.json()["added"] == 0
    assert overlapping.json()["added"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"start": "20000000", "count": 1},
        {"start": 20000000, "count": True},
        {"start": 99999999, "count": 2},
        {"start": 123, "count": 1},
        {"start": 20000000, "count": 1, "customer_name": "  "},
    ],
)
async def test_control_meters_rejects_invalid_payloads(client, payload):
    response = await client.post("/control/meters", json=payload)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_CONTROL_METERS"


@pytest.mark.asyncio
async def test_control_reset_state_restores_defaults_and_clears_payments(client):
    await client.post("/control/meters", json={"start": 40000000, "count": 1})
    paid = await client.post(
        "/v2/payments",
        json={
            "client_reference": "PAY-E-V2-STATE-1",
            "meter_id": "12345678",
            "amount_piasters": 35000,
        },
        headers=v2_headers(),
    )
    assert paid.status_code == 200

    reset = await client.post("/control/reset_state")
    assert reset.json() == {"status": "RESET"}
    assert settlement_rows(await client.get("/settlements/latest")) == []

    unknown = await client.get("/v1/inquiries/40000000")
    assert unknown.status_code == 404
    replay = await client.post(
        "/v2/payments",
        json={
            "client_reference": "PAY-E-V2-STATE-1",
            "meter_id": "12345678",
            "amount_piasters": 35000,
        },
        headers=v2_headers(),
    )
    assert replay.status_code == 200
    assert replay.json()["biller_reference"] == "ECO-5001"


@pytest.mark.asyncio
async def test_settlement_csv_lists_each_recorded_success_once(client):
    payload = v2_payload("PAY-E-V2-SETTLE-1")
    first = await client.post("/v2/payments", json=payload, headers=v2_headers())
    second = await client.post("/v2/payments", json=payload, headers=v2_headers())
    assert first.status_code == second.status_code == 200

    rows = settlement_rows(await client.get("/settlements/latest"))
    assert rows == [
        {
            "biller_reference": first.json()["biller_reference"],
            "paylink_reference": "PAY-E-V2-SETTLE-1",
            "amount": "350.00",
            "status": "SUCCESS",
            "paid_at": first.json()["paid_at"],
        }
    ]


@pytest.mark.asyncio
async def test_settlement_csv_lists_failed_payment_with_empty_biller_fields(client):
    response = await client.post(
        "/v1/payments",
        json={
            "paylink_reference": "PAY-E-V1-SETTLE-FAIL",
            "meter_number": "99999999",
            "amount": "350.00",
        },
    )
    assert response.status_code == 404

    rows = settlement_rows(await client.get("/settlements/latest"))
    assert rows == [
        {
            "biller_reference": "",
            "paylink_reference": "PAY-E-V1-SETTLE-FAIL",
            "amount": "350.00",
            "status": "FAILED",
            "paid_at": "",
        }
    ]


@pytest.mark.asyncio
async def test_settlement_mismatch_changes_csv_only_until_reset(client):
    payload = v2_payload("PAY-E-V2-MISMATCH")
    first = await client.post("/v2/payments", json=payload, headers=v2_headers())
    assert first.status_code == 200

    configured = await client.post(
        "/control/mode",
        json={
            "mode": "settlement_mismatch",
            "value": {"paylink_reference": "PAY-E-V2-MISMATCH", "status": "FAILED"},
        },
    )
    assert configured.status_code == 200
    assert configured.json()["mode"] == "settlement_mismatch"

    rows = settlement_rows(await client.get("/settlements/latest"))
    assert rows == [
        {
            "biller_reference": first.json()["biller_reference"],
            "paylink_reference": "PAY-E-V2-MISMATCH",
            "amount": "350.00",
            "status": "FAILED",
            "paid_at": first.json()["paid_at"],
        }
    ]

    replay = await client.post("/v2/payments", json=payload, headers=v2_headers())
    assert replay.status_code == 200
    assert replay.json()["status"] == "SUCCESS"

    assert (await client.post("/control/reset")).json() == {"status": "RESET"}
    rows = settlement_rows(await client.get("/settlements/latest"))
    assert rows[0]["status"] == "SUCCESS"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "value",
    [
        None,
        "PL-E-1",
        {},
        {"paylink_reference": "", "status": "SUCCESS"},
        {"paylink_reference": "PL-E-1", "status": "PENDING"},
        {"paylink_reference": "PL-E-1", "status": "success"},
    ],
)
async def test_settlement_mismatch_rejects_invalid_value(client, value):
    response = await client.post(
        "/control/mode",
        json={"mode": "settlement_mismatch", "value": value},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "INVALID_CONTROL_MODE"
