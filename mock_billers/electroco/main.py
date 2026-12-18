import asyncio
import re
from datetime import UTC, datetime
from decimal import Decimal

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

BILL_AMOUNT = Decimal("350.00")
BILL_AMOUNT_PIASTERS = 35000
AMOUNT_PATTERN = re.compile(r"^\d+\.\d{2}$")
CUSTOMERS = {"12345678": "Test Customer"}

ERRORS = {
    "METER_NOT_FOUND": (404, "The supplied meter number was not found."),
    "ALREADY_PAID": (409, "The bill was already paid."),
    "AMOUNT_MISMATCH": (422, "Requested amount does not match the bill."),
    "SERVICE_UNAVAILABLE": (503, "ElectroCo cannot process the request."),
    "INVALID_SIGNATURE": (401, "A valid X-Signature header is required."),
}


def error_body(reference, code):
    return {
        "paylink_reference": reference,
        "error": {
            "code": code,
            "message": ERRORS[code][1],
        },
    }


def create_app():
    mode = {"name": "normal", "value": None}
    customers = dict(CUSTOMERS)
    payments = {}
    paid_meters = set()
    app = FastAPI()

    async def deliver(meter, status, body):
        if mode["name"] == "silent":
            await asyncio.Event().wait()

        if mode["name"] == "slow" or meter == "00000012":
            await asyncio.sleep(12)

        return JSONResponse(status_code=status, content=body)

    # V1 inquiry
    @app.get("/v1/inquiries/{meter_number}")
    async def inquiry(meter_number: str, paylink_reference: str = ""):
        if mode["name"] == "refuse":
            code = mode["value"]
            return await deliver(
                meter_number,
                ERRORS[code][0],
                error_body(paylink_reference, code),
            )

        if meter_number not in customers:
            code = "METER_NOT_FOUND"
            return await deliver(
                meter_number,
                ERRORS[code][0],
                error_body(paylink_reference, code),
            )

        body = {
            "paylink_reference": paylink_reference,
            "meter_number": meter_number,
            "customer_name": customers[meter_number],
            "bill_amount": str(BILL_AMOUNT),
            "currency": "EGP",
            "status": "FOUND",
        }

        return await deliver(meter_number, 200, body)

    # V1 payment
    @app.post("/v1/payments")
    async def payment(request: Request):
        try:
            data = await request.json()
        except ValueError:
            data = {}

        if not isinstance(data, dict):
            data = {}

        reference = data.get("paylink_reference")
        meter = data.get("meter_number")
        amount = data.get("amount")

        if not isinstance(reference, str) or not reference:
            code = "METER_NOT_FOUND"
            return JSONResponse(
                status_code=404,
                content=error_body(reference, code),
            )

        if reference in payments:
            status, body = payments[reference]
            return JSONResponse(status_code=status, content=body)

        if mode["name"] == "refuse":
            code = mode["value"]
            status, body = ERRORS[code][0], error_body(reference, code)

        elif not isinstance(meter, str) or meter not in customers:
            code = "METER_NOT_FOUND"
            status, body = ERRORS[code][0], error_body(reference, code)

        elif meter in paid_meters:
            code = "ALREADY_PAID"
            status, body = ERRORS[code][0], error_body(reference, code)

        elif not isinstance(amount, str) or not AMOUNT_PATTERN.fullmatch(amount):
            code = "AMOUNT_MISMATCH"
            status, body = ERRORS[code][0], error_body(reference, code)

        elif Decimal(amount) != BILL_AMOUNT:
            code = "AMOUNT_MISMATCH"
            status, body = ERRORS[code][0], error_body(reference, code)

        else:
            status = 200
            body = {
                "paylink_reference": reference,
                "biller_reference": f"ECO-{5001 + len(payments)}",
                "amount": amount,
                "currency": "EGP",
                "status": "SUCCESS",
                "paid_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
            }
            paid_meters.add(meter)

        payments[reference] = (status, body)

        return await deliver(meter, status, body)

    # V2 payment
    @app.post("/v2/payments")
    async def payment_v2(request: Request):
        try:
            data = await request.json()
        except ValueError:
            data = {}

        if not isinstance(data, dict):
            data = {}

        reference = data.get("client_reference")
        meter = data.get("meter_id")
        amount_piasters = data.get("amount_piasters")

        if not isinstance(reference, str) or not reference:
            code = "METER_NOT_FOUND"
            return JSONResponse(
                status_code=404,
                content=error_body(reference, code),
            )

        # Validate signature before checking idempotency.
        # Our own decision (not in ElectroCo contract): missing/blank
        # X-Signature is rejected with 401 INVALID_SIGNATURE.
        if not request.headers.get("X-Signature", "").strip():
            code = "INVALID_SIGNATURE"
            return JSONResponse(
                status_code=401,
                content=error_body(reference, code),
            )

        # Return the original result for an existing payment.
        if reference in payments:
            status, body = payments[reference]
            return JSONResponse(status_code=status, content=body)

        if mode["name"] == "refuse":
            code = mode["value"]
            status, body = ERRORS[code][0], error_body(reference, code)

        elif not isinstance(meter, str) or meter not in customers:
            code = "METER_NOT_FOUND"
            status, body = ERRORS[code][0], error_body(reference, code)

        elif meter in paid_meters:
            code = "ALREADY_PAID"
            status, body = ERRORS[code][0], error_body(reference, code)

        # Strictly accept JSON integers, not bools, floats, or strings.
        elif type(amount_piasters) is not int:
            code = "AMOUNT_MISMATCH"
            status, body = ERRORS[code][0], error_body(reference, code)

        # Accept any positive integer amount in piasters.
        elif amount_piasters != BILL_AMOUNT_PIASTERS:
            code = "AMOUNT_MISMATCH"
            status, body = ERRORS[code][0], error_body(reference, code)
        else:
            amount_egp = Decimal(amount_piasters) / Decimal("100")

            status = 200
            body = {
                "paylink_reference": reference,
                "biller_reference": f"ECO-{5001 + len(payments)}",
                "amount": f"{amount_egp:.2f}",
                "currency": "EGP",
                "status": "SUCCESS",
                "paid_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
            }

            paid_meters.add(meter)

        payments[reference] = (status, body)

        return await deliver(meter, status, body)

    # Control endpoints
    @app.post("/control/mode")
    async def set_mode(request: Request):
        try:
            data = await request.json()
        except ValueError:
            data = {}

        if not isinstance(data, dict):
            data = {}

        name = data.get("mode")
        value = data.get("value")

        valid = (
            (name == "normal" and "value" not in data)
            or (name == "slow" and type(value) is int and value == 12000)
            or (name == "refuse" and ("value" not in data or value in ERRORS))
            or (name == "silent" and "value" not in data)
        )

        if not valid:
            return JSONResponse(
                status_code=400,
                content={
                    "error": {
                        "code": "INVALID_CONTROL_MODE",
                        "message": "Unsupported mode or invalid value.",
                    }
                },
            )

        mode["name"] = name
        mode["value"] = (
            value
            if name == "refuse" and value
            else "SERVICE_UNAVAILABLE"
            if name == "refuse"
            else value
        )

        return {"mode": name, "value": mode["value"]}

    @app.post("/control/meters")
    async def register_meters(request: Request):
        """Add 8-digit test meters for load tests without changing the default data."""
        try:
            data = await request.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            data = {}

        start = data.get("start")
        count = data.get("count")
        customer_name = data.get("customer_name", "Load Test Customer")
        valid = (
            type(start) is int
            and type(count) is int
            and 1 <= count <= 100000
            and 10000000 <= start <= 99999999
            and start + count - 1 <= 99999999
            and isinstance(customer_name, str)
            and bool(customer_name.strip())
        )
        if not valid:
            return JSONResponse(
                status_code=400,
                content={
                    "error": {
                        "code": "INVALID_CONTROL_METERS",
                        "message": (
                            "Provide integer start/count for 8-digit meters and a customer_name."
                        ),
                    }
                },
            )

        added = 0
        for offset in range(count):
            meter = f"{start + offset:08d}"
            if meter not in customers:
                customers[meter] = customer_name.strip()
                added += 1
        return {
            "added": added,
            "start": f"{start:08d}",
            "end": f"{start + count - 1:08d}",
        }

    @app.post("/control/reset")
    async def reset_mode():
        mode.update(name="normal", value=None)
        return {"status": "RESET"}

    @app.post("/control/reset_state")
    async def reset_state():
        """Clear recorded payments, paid meters and extra test meters."""
        customers.clear()
        customers.update(CUSTOMERS)
        payments.clear()
        paid_meters.clear()
        return {"status": "RESET"}

    return app


app = create_app()

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=9001)
