import asyncio
import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import Response

BILL_AMOUNT = Decimal("240.00")
AMOUNT_PATTERN = re.compile(r"^\d+\.\d{2}$")
ERRORS = {
    "WATER_METER_UNKNOWN": (404, "Water meter does not exist."),
    "WATER_AMOUNT_EXCEEDED": (422, "Paid value cannot exceed the bill amount."),
    "WATER_ACCOUNT_BLOCKED": (409, "Water account cannot accept payment."),
    "WATER_SYSTEM_ERROR": (503, "AquaCo system error."),
}


def xml_response(root_name, fields, status=200):
    root = ET.Element(root_name)
    for name, value in fields.items():
        ET.SubElement(root, name).text = str(value)
    content = ET.tostring(root, encoding="unicode")
    return Response(content, status_code=status, media_type="application/xml")


def error_response(root_name, reference, code):
    status, message = ERRORS[code]
    return xml_response(
        root_name,
        {
            "PayLinkReference": reference or "",
            "Result": "FAILED",
            "ErrorCode": code,
            "Message": message,
        },
        status,
    )


def parse_xml(body):
    try:
        root = ET.fromstring(body)
        return {child.tag: child.text or "" for child in root}
    except ET.ParseError:
        return None


def create_app(normal_delay=3.0):
    app = FastAPI()
    mode = {"name": "normal", "value": None}
    payments = {}

    async def deliver(response):
        if mode["name"] == "silent":
            await asyncio.Event().wait()
        await asyncio.sleep(12 if mode["name"] == "slow" else normal_delay)
        return response

    @app.post("/soap/inquiry")
    async def inquiry(request: Request):
        data = parse_xml(await request.body())
        if data is None or not data.get("PayLinkReference") or not data.get("WaterMeterNo"):
            return xml_response(
                "Error",
                {
                    "ErrorCode": "INVALID_XML",
                    "Message": "Malformed or incomplete XML request.",
                },
                400,
            )

        reference = data["PayLinkReference"]
        meter = data["WaterMeterNo"]
        if meter != "87654321":
            response = error_response("InquiryResponse", reference, "WATER_METER_UNKNOWN")
        else:
            response = xml_response(
                "InquiryResponse",
                {
                    "PayLinkReference": reference,
                    "WaterMeterNo": meter,
                    "CustomerName": "Test Customer",
                    "BillAmount": str(BILL_AMOUNT),
                    "Currency": "EGP",
                    "Result": "FOUND",
                },
            )
        return await deliver(response)

    @app.post("/soap/payment")
    async def payment(request: Request):
        data = parse_xml(await request.body())
        if data is None or not all(
            data.get(k) for k in ("PayLinkReference", "WaterMeterNo", "PaidValue")
        ):
            return xml_response(
                "Error",
                {
                    "ErrorCode": "INVALID_XML",
                    "Message": "Malformed or incomplete XML request.",
                },
                400,
            )

        reference = data["PayLinkReference"]
        if reference in payments:
            status, content = payments[reference]
            return await deliver(
                Response(content, status_code=status, media_type="application/xml")
            )

        meter, value = data["WaterMeterNo"], data["PaidValue"]
        if meter != "87654321":
            code = "WATER_METER_UNKNOWN"
        elif not AMOUNT_PATTERN.fullmatch(value):
            return xml_response(
                "Error",
                {
                    "ErrorCode": "INVALID_AMOUNT",
                    "Message": "PaidValue must have exactly two decimal places.",
                },
                400,
            )
        else:
            try:
                amount = Decimal(value)
            except InvalidOperation:
                amount = None
            code = "WATER_AMOUNT_EXCEEDED" if amount is not None and amount > BILL_AMOUNT else None

        if mode["name"] == "refuse":
            code = mode["value"]

        if code:
            response = error_response("PaymentResponse", reference, code)
        else:
            response = xml_response(
                "PaymentResponse",
                {
                    "PayLinkReference": reference,
                    "BillerReference": f"AQU-{7001 + len(payments)}",
                    "PaidValue": value,
                    "Currency": "EGP",
                    "Result": "SUCCESS",
                    "PaidAt": datetime.now(UTC)
                    .isoformat(timespec="seconds")
                    .replace("+00:00", "Z"),
                },
            )

        payments[reference] = (response.status_code, response.body)
        return await deliver(response)

    @app.post("/control/mode")
    async def set_mode(request: Request):
        data = await request.json()
        name, value = data.get("mode"), data.get("value")
        valid = (
            (name == "normal" and "value" not in data)
            or (name == "silent" and "value" not in data)
            or (name == "slow" and type(value) is int and value == 12000)
            or (name == "refuse" and isinstance(value, str) and value in ERRORS)
        )
        if not valid:
            return Response(
                '{"error":"INVALID_CONTROL_MODE"}',
                status_code=400,
                media_type="application/json",
            )
        mode.update(name=name, value=value)
        return {"mode": name, "value": value}

    @app.post("/control/reset")
    async def reset_mode():
        mode.update(name="normal", value=None)
        return {"status": "RESET"}

    return app


app = create_app()

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=9002)
