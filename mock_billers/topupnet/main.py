import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)

CallbackSender = Callable[[str, dict], Awaitable[None]]


async def send_callback(url: str, body: dict) -> None:
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(url, json=body)
        response.raise_for_status()


def create_app(
    callback_delay: float = 5.0,
    slow_delay: float = 12.0,
    callback_sender: CallbackSender | None = None,
) -> FastAPI:
    """Create an isolated TopUpNet mock application."""
    app = FastAPI()
    sender = callback_sender or send_callback

    state = {
        "recharges": {},
        "next_reference": 8001,
        "mode": "normal",
        "value": None,
    }

    def error(reference, status, code, message):
        return JSONResponse(
            status_code=status,
            content={
                "paylink_reference": reference,
                "error": {"code": code, "message": message},
            },
        )

    async def deliver_callback(url: str, body: dict, count: int) -> None:
        await asyncio.sleep(callback_delay)

        for _ in range(count):
            try:
                await sender(url, body.copy())
            except Exception:
                logger.exception(
                    "TopUpNet callback delivery failed: %s",
                    body["paylink_reference"],
                )

    @app.post("/v1/recharges")
    async def create_recharge(request: Request):
        try:
            data = await request.json()
        except Exception:
            return error(None, 400, "INVALID_REQUEST", "Invalid JSON body.")

        if not isinstance(data, dict):
            return error(None, 400, "INVALID_REQUEST", "Invalid JSON body.")

        reference = data.get("paylink_reference")
        phone = data.get("phone_number")
        amount = data.get("amount")
        currency = data.get("currency")
        callback_url = data.get("callback_url")

        if not isinstance(reference, str) or not reference:
            return error(reference, 400, "INVALID_REQUEST", "Invalid reference.")

        if not isinstance(phone, str) or not re.fullmatch(r"01\d{9}", phone):
            return error(
                reference,
                400,
                "INVALID_PHONE",
                "The supplied phone number is invalid.",
            )

        if not isinstance(amount, str) or not re.fullmatch(r"\d+\.\d{2}", amount):
            return error(
                reference,
                422,
                "INVALID_AMOUNT",
                "Amount must be a positive decimal string with two places.",
            )

        try:
            parsed_amount = Decimal(amount)
        except InvalidOperation:
            parsed_amount = Decimal("0")

        if not parsed_amount.is_finite() or parsed_amount <= 0:
            return error(
                reference,
                422,
                "INVALID_AMOUNT",
                "Amount must be greater than zero.",
            )

        if currency != "EGP":
            return error(reference, 400, "INVALID_REQUEST", "Unsupported currency.")

        if not isinstance(callback_url, str) or not callback_url:
            return error(reference, 400, "INVALID_REQUEST", "Invalid callback URL.")

        # Return the original acceptance for duplicate references.
        if reference in state["recharges"]:
            return JSONResponse(state["recharges"][reference])

        # Refusals are not recorded as accepted recharges.
        if state["mode"] == "refuse":
            return error(
                reference,
                503,
                "SERVICE_UNAVAILABLE",
                "TopUpNet cannot accept the recharge right now.",
            )

        biller_reference = f"TOP-{state['next_reference']}"
        state["next_reference"] += 1

        acceptance = {
            "paylink_reference": reference,
            "biller_reference": biller_reference,
            "status": "ACCEPTED",
            "message": "Recharge request accepted.",
        }

        # Record the recharge before scheduling or delaying anything.
        state["recharges"][reference] = acceptance

        # This phone number is configured to produce a failed callback.
        if phone == "01000000002":
            callback = {
                "paylink_reference": reference,
                "biller_reference": biller_reference,
                "status": "FAILED",
                "error_code": "TOPUP_FAILED",
                "message": "The recharge could not be completed.",
            }
        else:
            callback = {
                "paylink_reference": reference,
                "biller_reference": biller_reference,
                "status": "SUCCESS",
                "completed_at": datetime.now(UTC).isoformat(),
            }

        callback_count = state["value"] if state["mode"] == "duplicate_callback" else 1

        asyncio.create_task(deliver_callback(callback_url, callback, callback_count))

        if state["mode"] == "silent":
            await asyncio.Event().wait()

        if state["mode"] == "slow":
            await asyncio.sleep(slow_delay)

        return JSONResponse(acceptance)

    @app.post("/control/mode")
    async def set_mode(request: Request):
        if "application/json" not in request.headers.get("content-type", ""):
            return error(None, 400, "INVALID_MODE", "Expected JSON control body.")

        try:
            data = await request.json()
        except Exception:
            return error(None, 400, "INVALID_MODE", "Invalid JSON control body.")

        if not isinstance(data, dict):
            return error(None, 400, "INVALID_MODE", "Invalid control body.")

        mode = data.get("mode")
        value = data.get("value")

        if mode == "normal" and "value" not in data:
            state.update(mode="normal", value=None)
        elif mode == "slow" and type(value) is int and value == 12000:
            state.update(mode="slow", value=value)
        elif mode == "refuse" and value == "SERVICE_UNAVAILABLE":
            state.update(mode="refuse", value=value)
        elif mode == "silent" and "value" not in data:
            state.update(mode="silent", value=None)
        elif mode == "duplicate_callback" and type(value) is int and value == 2:
            state.update(mode="duplicate_callback", value=value)
        else:
            return error(None, 400, "INVALID_MODE", "Unsupported mode or value.")

        return {"mode": state["mode"], "value": state["value"]}

    @app.post("/control/reset")
    async def reset():
        state.update(mode="normal", value=None)
        return {"message": "TopUpNet mock reset."}

    return app


app = create_app()
