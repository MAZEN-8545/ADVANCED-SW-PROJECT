import csv
import io
from xml.etree import ElementTree as ET

import httpx
import pytest
import pytest_asyncio

from mock_billers.aquaco import main

HEADER = "biller_reference,paylink_reference,amount,status,paid_at"


def settlement_rows(response):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.text.splitlines()[0] == HEADER
    return list(csv.DictReader(io.StringIO(response.text)))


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


@pytest.mark.asyncio
async def test_settlement_csv_lists_paid_value_once(client):
    payload = payment_xml("PAY-A-SETTLE-001", amount="100.00")
    first = await client.post("/soap/payment", content=payload)
    second = await client.post("/soap/payment", content=payload)
    assert first.status_code == second.status_code == 200

    rows = settlement_rows(await client.get("/settlements/latest"))
    assert rows == [
        {
            "biller_reference": get_field(first, "BillerReference"),
            "paylink_reference": "PAY-A-SETTLE-001",
            "amount": "100.00",
            "status": "SUCCESS",
            "paid_at": get_field(first, "PaidAt"),
        }
    ]


@pytest.mark.asyncio
async def test_settlement_csv_lists_failed_payment_with_empty_biller_fields(client):
    response = await client.post(
        "/soap/payment",
        content=payment_xml("PAY-A-SETTLE-FAIL", amount="240.01"),
    )
    assert response.status_code == 422

    rows = settlement_rows(await client.get("/settlements/latest"))
    assert rows == [
        {
            "biller_reference": "",
            "paylink_reference": "PAY-A-SETTLE-FAIL",
            "amount": "240.01",
            "status": "FAILED",
            "paid_at": "",
        }
    ]


@pytest.mark.asyncio
async def test_settlement_mismatch_changes_csv_only_until_reset(client):
    payload = payment_xml("PAY-A-MISMATCH-001")
    first = await client.post("/soap/payment", content=payload)
    assert first.status_code == 200

    configured = await client.post(
        "/control/mode",
        json={
            "mode": "settlement_mismatch",
            "value": {"paylink_reference": "PAY-A-MISMATCH-001", "status": "FAILED"},
        },
    )
    assert configured.status_code == 200
    assert configured.json()["mode"] == "settlement_mismatch"

    rows = settlement_rows(await client.get("/settlements/latest"))
    assert rows[0]["status"] == "FAILED"
    assert rows[0]["biller_reference"] == get_field(first, "BillerReference")

    replay = await client.post("/soap/payment", content=payload)
    assert replay.status_code == 200
    assert get_field(replay, "Result") == "SUCCESS"

    assert (await client.post("/control/reset")).json() == {"status": "RESET"}
    rows = settlement_rows(await client.get("/settlements/latest"))
    assert rows[0]["status"] == "SUCCESS"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "value",
    [
        None,
        "PL-A-1",
        {},
        {"paylink_reference": "", "status": "SUCCESS"},
        {"paylink_reference": "PL-A-1", "status": "PENDING"},
    ],
)
async def test_settlement_mismatch_rejects_invalid_value(client, value):
    response = await client.post(
        "/control/mode",
        json={"mode": "settlement_mismatch", "value": value},
    )
    assert response.status_code == 400
    assert response.json()["error"] == "INVALID_CONTROL_MODE"


@pytest.mark.asyncio
async def test_second_payment_for_paid_meter_is_rejected_and_replay_kept(client):
    first_payload = payment_xml("PAY-A-PAID-001")
    first = await client.post("/soap/payment", content=first_payload)
    assert first.status_code == 200
    assert get_field(first, "Result") == "SUCCESS"

    second = await client.post(
        "/soap/payment",
        content=payment_xml("PAY-A-PAID-002"),
    )
    assert second.status_code == 409
    assert get_field(second, "Result") == "FAILED"
    assert get_field(second, "ErrorCode") == "WATER_ALREADY_PAID"
    assert get_field(second, "Message") == "The water bill has already been paid."

    replay = await client.post("/soap/payment", content=first_payload)
    assert replay.status_code == 200
    assert replay.content == first.content

    rows = settlement_rows(await client.get("/settlements/latest"))
    assert [(row["paylink_reference"], row["status"]) for row in rows] == [
        ("PAY-A-PAID-001", "SUCCESS"),
        ("PAY-A-PAID-002", "FAILED"),
    ]
    assert rows[1]["biller_reference"] == ""


@pytest.mark.asyncio
async def test_failed_payment_does_not_mark_meter_paid(client):
    refused = await client.post(
        "/soap/payment",
        content=payment_xml("PAY-A-FAIL-NOT-PAID", amount="240.01"),
    )
    assert refused.status_code == 422

    paid = await client.post(
        "/soap/payment",
        content=payment_xml("PAY-A-AFTER-FAIL"),
    )
    assert paid.status_code == 200
    assert get_field(paid, "Result") == "SUCCESS"
