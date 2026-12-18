import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from mock_billers.settlements import (
    SettlementRecord,
    parse_settlement_mismatch,
    render_settlement_csv,
)

logger = logging.getLogger(__name__)
CallbackSender = Callable[[str, dict], Awaitable[None]]

DEFAULT_CALLBACK_SECRET = "dev-topupnet-callback-secret"


def callback_secret() -> str:
    """Secret used to sign callbacks (env TOPUPNET_CALLBACK_SECRET overrides the dev key)."""
    return os.environ.get("TOPUPNET_CALLBACK_SECRET", DEFAULT_CALLBACK_SECRET)


async def send_callback(
    url: str,
    body: dict,
    secret: str | None = None,
) -> None:
    """POST a callback payload to PayLink with a raw-body HMAC signature."""
    content = json.dumps(body, separators=(",", ":")).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    signing_secret = secret or callback_secret()
    if signing_secret:
        headers["X-Callback-Signature"] = hmac.new(
            signing_secret.encode("utf-8"),
            content,
            hashlib.sha256,
        ).hexdigest()
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(url, content=content, headers=headers)
        response.raise_for_status()


def create_app(
    callback_delay: float = 5.0,
    slow_delay: float = 12.0,
    callback_sender: CallbackSender | None = None,
    callback_secret: str | None = None,
    secret: str | None = None,
) -> FastAPI:
    """Create an isolated TopUpNet mock application."""
    app = FastAPI()
    resolved_secret = callback_secret if callback_secret is not None else secret
    if callback_sender is not None:
        sender = callback_sender
    else:

        async def sender(url: str, body: dict) -> None:
            await send_callback(url, body, resolved_secret)

    state = {
        "recharges": {},
        "next_ref": 8001,
        "mode": "normal",
        "value": None,
        "callback_delay": callback_delay,
        "slow_delay": slow_delay,
    }
    settlements: dict[str, SettlementRecord] = {}
    defaults = (callback_delay, slow_delay)

    def error(reference: str | None, status: int, code: str, message: str) -> JSONResponse:
        return JSONResponse(
            status_code=status,
            content={"paylink_reference": reference, "error": {"code": code, "message": message}},
        )

    async def deliver_callback(url: str, body: dict, count: int) -> None:
        await asyncio.sleep(state["callback_delay"])
        for _ in range(count):
            try:
                await sender(url, body.copy())
            except Exception:
                logger.exception("TopUpNet callback delivery failed: %s", body["paylink_reference"])

    @app.post("/v1/recharges")
    async def create_recharge(request: Request) -> JSONResponse:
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
        # Return the original acceptance for duplicate references; schedule no second callback.
        if reference in state["recharges"]:
            return JSONResponse(state["recharges"][reference])
        if not isinstance(phone, str) or not re.fullmatch(r"01\d{9}", phone):
            return error(reference, 400, "INVALID_PHONE", "The supplied phone number is invalid.")
        if not isinstance(amount, str) or not re.fullmatch(r"\d+\.\d{2}", amount):
            return error(
                reference,
                422,
                "INVALID_AMOUNT",
                "Amount must be a positive decimal string with two places.",
            )
        try:
            parsed = Decimal(amount)
        except InvalidOperation:
            parsed = Decimal("0")
        if not parsed.is_finite() or parsed <= 0:
            return error(reference, 422, "INVALID_AMOUNT", "Amount must be greater than zero.")
        if currency != "EGP":
            return error(reference, 400, "INVALID_REQUEST", "Unsupported currency.")
        if not isinstance(callback_url, str) or not callback_url:
            return error(reference, 400, "INVALID_REQUEST", "Invalid callback URL.")

        # Refusals are not recorded as accepted recharges.
        if state["mode"] == "refuse":
            return error(
                reference,
                503,
                "SERVICE_UNAVAILABLE",
                "TopUpNet cannot accept the recharge right now.",
            )

        biller_reference = f"TOP-{state['next_ref']}"
        state["next_ref"] += 1
        acceptance = {
            "paylink_reference": reference,
            "biller_reference": biller_reference,
            "status": "ACCEPTED",
            "message": "Recharge request accepted.",
        }
        # Record the recharge before scheduling or delaying anything.
        state["recharges"][reference] = acceptance

        # Phone 01000000002 is a deterministic failure case for callback testing.
        if phone == "01000000002":
            callback = {
                "paylink_reference": reference,
                "biller_reference": biller_reference,
                "status": "FAILED",
                "error_code": "TOPUP_FAILED",
                "message": "The recharge could not be completed.",
            }
            settlement_status = "FAILED"
            settlement_paid_at = ""
        else:
            completed_at = datetime.now(UTC)
            callback = {
                "paylink_reference": reference,
                "biller_reference": biller_reference,
                "status": "SUCCESS",
                "completed_at": completed_at.isoformat(),
            }
            settlement_status = "SUCCESS"
            settlement_paid_at = completed_at.isoformat(timespec="seconds").replace("+00:00", "Z")

        settlements.setdefault(
            reference,
            SettlementRecord(
                biller_reference=biller_reference,
                paylink_reference=reference,
                amount=amount,
                status=settlement_status,
                paid_at=settlement_paid_at,
            ),
        )

        count = state["value"] if state["mode"] == "duplicate_callback" else 1
        asyncio.create_task(deliver_callback(callback_url, callback, count))
        if state["mode"] == "silent":
            await asyncio.Event().wait()
        if state["mode"] == "slow":
            await asyncio.sleep(state["slow_delay"])
        return JSONResponse(acceptance)

    @app.post("/control/mode")
    async def set_mode(request: Request) -> JSONResponse:
        try:
            data = await request.json()
        except Exception:
            return error(None, 400, "INVALID_MODE", "Invalid JSON control body.")
        if not isinstance(data, dict):
            return error(None, 400, "INVALID_MODE", "Invalid control body.")
        mode, value = data.get("mode"), data.get("value")
        valid = (
            (mode == "normal" and "value" not in data)
            or (mode == "slow" and type(value) is int and value == 12000)
            or (mode == "refuse" and value == "SERVICE_UNAVAILABLE")
            or (mode == "silent" and "value" not in data)
            or (mode == "duplicate_callback" and type(value) is int and value == 2)
            or (mode == "settlement_mismatch" and parse_settlement_mismatch(value) is not None)
        )
        if not valid:
            return error(None, 400, "INVALID_MODE", "Unsupported mode or value.")
        state["mode"], state["value"] = mode, (None if mode in {"normal", "silent"} else value)
        return JSONResponse({"mode": state["mode"], "value": state["value"]})

    @app.get("/settlements/latest")
    async def latest_settlement() -> Response:
        mismatch = state["value"] if state["mode"] == "settlement_mismatch" else None
        return Response(
            render_settlement_csv(settlements.values(), mismatch),
            media_type="text/csv",
        )

    @app.post("/control/reset")
    async def reset() -> JSONResponse:
        # Reset clears modes and restores default delays, not recorded recharges.
        state.update(mode="normal", value=None, callback_delay=defaults[0], slow_delay=defaults[1])
        return JSONResponse({"message": "TopUpNet mock reset."})

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=9003)
