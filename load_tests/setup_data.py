#!/usr/bin/env python3
"""Prepare isolated PayLink load-test data through public/admin APIs.

Run only against the disposable stack started by ``load_tests/stack.sh``.
It never resets mocks or databases: the ElectroCo meter call is additive and the
stack must be fresh (no prior benchmark payments for the generated payer set).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import subprocess
import sys
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_AUTH_SECRET = "loadtest-only-auth-secret-0123456789abcdef"


def utc_iso() -> str:
    return datetime.now(UTC).isoformat()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=os.environ.get("PAYLINK_LT_BASE_URL", "http://127.0.0.1:18000"),
    )
    parser.add_argument(
        "--electroco-url",
        default=os.environ.get("PAYLINK_LT_ELECTROCO_URL", "http://127.0.0.1:19001"),
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=ROOT / "load_tests" / "data" / "manifest.json",
    )
    parser.add_argument("--payers", type=int, default=1200)
    parser.add_argument("--payments-per-payer", type=int, default=5)
    parser.add_argument("--meter-start", type=int, default=20000000)
    parser.add_argument("--top-up-amount", default="2000.00")
    parser.add_argument("--service-id", default="electroco-prepaid")
    parser.add_argument("--fee-amount", default="2.50")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--admin-token", default=os.environ.get("PAYLINK_ADMIN_TOKEN"))
    parser.add_argument(
        "--auth-secret",
        default=os.environ.get(
            "PAYLINK_LT_AUTH_SECRET", os.environ.get("AUTH_TOKEN_SECRET", DEFAULT_AUTH_SECRET)
        ),
    )
    return parser.parse_args()


def mint_admin_token(secret: str) -> str:
    env = os.environ.copy()
    env["AUTH_TOKEN_SECRET"] = secret
    env.setdefault("AUTH_TOKEN_TTL_SECONDS", "7200")
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "issue_token.py"), "--role", "admin"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"could not mint admin token: {result.stderr.strip() or result.stdout.strip()}"
        )
    token = result.stdout.strip()
    if not token:
        raise RuntimeError("issue_token.py produced no token")
    return token


async def request_json(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    expected: int,
    label: str,
    **kwargs,
) -> tuple[int, dict]:
    try:
        response = await client.request(method, url, **kwargs)
    except httpx.HTTPError as error:
        raise RuntimeError(f"{label}: transport error: {error!r}") from error
    if response.status_code != expected:
        snippet = response.text[:500]
        raise RuntimeError(
            f"{label}: expected HTTP {expected}, got {response.status_code}: {snippet}"
        )
    try:
        payload = response.json()
    except ValueError as error:
        raise RuntimeError(f"{label}: response was not JSON: {response.text[:200]}") from error
    if not isinstance(payload, dict):
        raise RuntimeError(f"{label}: response JSON was not an object")
    return response.status_code, payload


async def map_limited(items: list, coroutine_factory, concurrency: int):
    semaphore = asyncio.Semaphore(concurrency)

    async def run(item):
        async with semaphore:
            return await coroutine_factory(item)

    return await asyncio.gather(*(run(item) for item in items))


async def prepare(args: argparse.Namespace) -> dict:
    base_url = args.base_url.rstrip("/")
    electroco_url = args.electroco_url.rstrip("/")
    service_id = args.service_id.strip()
    top_up_amount = Decimal(args.top_up_amount)
    fee_amount = Decimal(args.fee_amount)
    bill_amount = Decimal("350.00")
    total_payments = args.payers * args.payments_per_payer

    if args.payers <= 0 or args.payments_per_payer <= 0:
        raise ValueError("payers and payments-per-payer must be positive")
    if total_payments > 100000:
        raise ValueError("total payments exceed ElectroCo /control/meters limit of 100000")
    if not (10000000 <= args.meter_start <= 99999999):
        raise ValueError("meter-start must be an 8-digit integer")
    if args.meter_start + total_payments - 1 > 99999999:
        raise ValueError("meter range exceeds 8-digit meter space")
    cost_per_payer = (bill_amount + fee_amount) * args.payments_per_payer
    if top_up_amount < cost_per_payer:
        raise ValueError(
            f"top-up {top_up_amount} is below per-payer cost {cost_per_payer} "
            f"for {args.payments_per_payer} payments"
        )

    run_id = args.run_id or (
        datetime.now(UTC).strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2)
    )
    epoch_ms = int(time.time() * 1000)
    phone_suffix = f"{epoch_ms % 100_000_000:08d}"
    phones = [f"01{phone_suffix}{index + 1:05d}" for index in range(args.payers)]
    if len(set(phones)) != len(phones):
        raise RuntimeError("generated duplicate phone numbers")

    admin_token = args.admin_token or mint_admin_token(args.auth_secret)
    started_at = utc_iso()
    started_epoch = time.time()

    limits = httpx.Limits(
        max_connections=max(20, args.concurrency * 2),
        max_keepalive_connections=max(10, args.concurrency),
    )
    timeout = httpx.Timeout(30.0, connect=5.0)
    async with httpx.AsyncClient(limits=limits, timeout=timeout) as client:
        _, health = await request_json(
            client, "GET", f"{base_url}/health", expected=200, label="health check"
        )
        if health.get("database") != "up":
            raise RuntimeError(f"load-test API database is not up: {health}")

        print(f"[setup] run_id={run_id} target={base_url} electroco={electroco_url}")
        print(
            f"[setup] adding fee rule {service_id!r}: fixed {fee_amount} "
            "(existing fresh DB has no matching default rule)"
        )
        _, fee_response = await request_json(
            client,
            "PUT",
            f"{base_url}/api/admin/fees/rules/{service_id}",
            expected=200,
            label="fee rule setup",
            headers={"Authorization": f"Bearer {admin_token}"},
            json={
                "reason": "disposable load-test setup: fixed ElectroCo fee",
                "rule": {"type": "fixed", "amount": str(fee_amount)},
            },
        )
        configured_fee = fee_response.get("fees", {}).get(service_id)
        if not isinstance(configured_fee, dict) or configured_fee.get("amount") != str(fee_amount):
            raise RuntimeError(f"fee rule verification failed: {fee_response}")

        print(
            f"[setup] registering {total_payments} unique ElectroCo meters "
            f"({args.meter_start}..{args.meter_start + total_payments - 1})"
        )
        _, meter_response = await request_json(
            client,
            "POST",
            f"{electroco_url}/control/meters",
            expected=200,
            label="ElectroCo meter registration",
            json={
                "start": args.meter_start,
                "count": total_payments,
                "customer_name": "PayLink Load Test",
            },
        )
        if meter_response.get("added") != total_payments:
            raise RuntimeError(
                "ElectroCo registered "
                f"{meter_response.get('added')} of {total_payments} meters; "
                "the mock was not fresh. No reset was performed; use a fresh disposable stack."
            )

        print(f"[setup] registering {args.payers} customer accounts")
        accounts: list[dict] = []

        async def register_customer(index: int) -> dict:
            phone = phones[index]
            _, body = await request_json(
                client,
                "POST",
                f"{base_url}/accounts/customers",
                expected=201,
                label=f"register customer {index + 1}",
                json={
                    "phone_number": phone,
                    "display_name": f"Load Payer {index + 1}",
                },
            )
            return {
                "index": index,
                "phone_number": phone,
                "account_id": body["id"],
            }

        accounts = await map_limited(list(range(args.payers)), register_customer, args.concurrency)

        print(f"[setup] issuing {args.payers} bearer tokens")
        tokens: dict[int, str] = {}

        async def issue_token(account: dict) -> None:
            _, body = await request_json(
                client,
                "POST",
                f"{base_url}/auth/token",
                expected=200,
                label=f"issue token {account['index'] + 1}",
                json={"phone_number": account["phone_number"]},
            )
            if body.get("role") != "customer":
                raise RuntimeError(f"unexpected role for payer {account['index'] + 1}: {body}")
            if body.get("account_id") != account["account_id"]:
                raise RuntimeError(f"account id mismatch for payer {account['index'] + 1}")
            tokens[account["index"]] = body["access_token"]

        await map_limited(accounts, issue_token, args.concurrency)

        print(
            f"[setup] funding {args.payers} wallets with {top_up_amount} EGP each "
            "(POST /wallet/top-ups/card)"
        )

        async def fund_wallet(account: dict) -> None:
            index = account["index"]
            _, body = await request_json(
                client,
                "POST",
                f"{base_url}/wallet/top-ups/card",
                expected=201,
                label=f"top-up payer {index + 1}",
                headers={
                    "Authorization": f"Bearer {tokens[index]}",
                    "Idempotency-Key": f"lt-topup-{run_id}-{index + 1:04d}",
                },
                json={"amount": str(top_up_amount), "card_token": "ok-load-test-card"},
            )
            if body.get("status") != "COMPLETED":
                raise RuntimeError(f"top-up for payer {index + 1} was not completed: {body}")

        await map_limited(accounts, fund_wallet, args.concurrency)

    for account in accounts:
        account["token"] = tokens[account["index"]]

    finished_at = utc_iso()
    manifest = {
        "run_id": run_id,
        "stack_prefix": os.environ.get("PAYLINK_LT_PREFIX", "paylink-lt"),
        "setup_started_at": started_at,
        "setup_finished_at": finished_at,
        "setup_started_epoch": started_epoch,
        "setup_finished_epoch": time.time(),
        "base_url": base_url,
        "electroco_url": electroco_url,
        "service_id": service_id,
        "bill_amount": str(bill_amount),
        "fee_amount": str(fee_amount),
        "total_per_payment": str(bill_amount + fee_amount),
        "top_up_amount": str(top_up_amount),
        "payers_count": args.payers,
        "payments_per_payer": args.payments_per_payer,
        "total_payments": total_payments,
        "meter_start": args.meter_start,
        "meter_end": args.meter_start + total_payments - 1,
        "payer_phone_prefix": f"01{phone_suffix}",
        "idempotency": {
            "top_up_prefix": f"lt-topup-{run_id}-",
            "payment_prefix": f"lt-pay-{run_id}-",
        },
        "payers": [
            {
                "index": account["index"],
                "phone_number": account["phone_number"],
                "account_id": account["account_id"],
                "token": account["token"],
            }
            for account in sorted(accounts, key=lambda item: item["index"])
        ],
    }

    output: Path = args.manifest
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(output.suffix + ".tmp")
    temp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    os.chmod(temp, 0o600)
    temp.replace(output)
    print(f"[setup] complete: {total_payments} meters, {args.payers} payers, manifest={output}")
    return manifest


def main() -> int:
    args = parse_args()
    try:
        asyncio.run(prepare(args))
    except Exception as error:
        print(f"[setup] FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
