#!/usr/bin/env python3
"""Download each biller's latest settlement CSV and generate reconciliation reports.

This is the operator/cron entry point for US-31 (nightly reconciliation). It runs
inside the same environment as the API so it uses ``DATABASE_URL``,
``AUTH_TOKEN_SECRET`` and ``BILLERS_CONFIG`` (or the biller env overrides).

Usage:
    python scripts/reconcile_settlements.py --date 2026-12-18
    python scripts/reconcile_settlements.py --date 2026-12-18 --biller ELECTROCO
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.orm import Session, sessionmaker

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.biller_integration.config import load_config  # noqa: E402
from app.reconciliation import ReconciliationService  # noqa: E402

FetchSettlement = Callable[[str, Mapping[str, Any]], str]


@dataclass(frozen=True)
class ReconciliationResult:
    """Outcome of downloading and reconciling one biller's file."""

    biller_code: str
    ok: bool
    report_id: str | None = None
    differences: int = 0
    error: str | None = None


def settlement_url(base_url: str) -> str:
    """Build the documented ``GET /settlements/latest`` URL for one biller."""
    return f"{base_url.rstrip('/')}/settlements/latest"


def download_settlement(
    client: httpx.Client,
    *,
    code: str,
    config: Mapping[str, Any],
) -> str:
    """Fetch one biller's latest settlement CSV."""
    base_url = config.get("base_url")
    if not isinstance(base_url, str) or not base_url.strip():
        raise ValueError(f"{code}: biller base_url is required")
    timeout = config.get("timeout_s", 10.0)
    if not isinstance(timeout, int | float) or isinstance(timeout, bool) or timeout <= 0:
        timeout = 10.0
    response = client.get(settlement_url(base_url), timeout=float(timeout))
    response.raise_for_status()
    return response.text


def reconcile_settlements(
    sessions: sessionmaker[Session],
    service: ReconciliationService,
    billers: Mapping[str, Mapping[str, Any]],
    *,
    settlement_date: date,
    fetch: FetchSettlement,
    codes: Sequence[str] | None = None,
) -> list[ReconciliationResult]:
    """Download and commit one reconciliation report per selected biller."""
    normalized = {str(code).upper(): config for code, config in billers.items()}
    requested = [str(code).upper() for code in codes] if codes else list(normalized)
    selected = list(dict.fromkeys(requested))
    results: list[ReconciliationResult] = []
    for code in selected:
        config = normalized.get(code)
        if not isinstance(config, Mapping):
            results.append(
                ReconciliationResult(
                    biller_code=code,
                    ok=False,
                    error="unknown or unconfigured biller",
                )
            )
            continue
        try:
            csv_text = fetch(code, config)
            with sessions() as session:
                report = service.reconcile(
                    session,
                    biller_code=code,
                    settlement_date=settlement_date,
                    file_name=f"{code.lower()}-{settlement_date.isoformat()}.csv",
                    csv_text=csv_text,
                    complete=True,
                    verified=True,
                )
                differences = len(report.differences)
                report_id = str(report.id)
                session.commit()
        except Exception as error:  # noqa: BLE001 - job reports per-biller failures
            results.append(
                ReconciliationResult(
                    biller_code=code,
                    ok=False,
                    error=str(error) or type(error).__name__,
                )
            )
        else:
            results.append(
                ReconciliationResult(
                    biller_code=code,
                    ok=True,
                    report_id=report_id,
                    differences=differences,
                )
            )
    return results


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("date must be YYYY-MM-DD") from error


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Download latest biller settlements and run reconciliation"
    )
    parser.add_argument("--date", type=_parse_date, default=date.today())
    parser.add_argument(
        "--biller",
        action="append",
        dest="biller_codes",
        help="Biller code to reconcile (repeatable; default all configured billers)",
    )
    args = parser.parse_args(argv)

    try:
        config = load_config()
    except Exception as error:  # noqa: BLE001 - CLI reports config failure cleanly
        print(f"Could not load biller configuration: {error}", file=sys.stderr)
        return 2
    billers = config.get("billers")
    if not isinstance(billers, dict):
        print("Biller configuration has no 'billers' mapping", file=sys.stderr)
        return 2

    from app.main import create_default_app
    from app.shared.db import SessionLocal

    application = create_default_app()
    service = application.state.reconciliation_service
    if not isinstance(service, ReconciliationService):
        print(
            "AUTH_TOKEN_SECRET must be configured to run reconciliation",
            file=sys.stderr,
        )
        return 2

    with httpx.Client() as client:

        def fetch(code: str, biller_config: Mapping[str, Any]) -> str:
            return download_settlement(client, code=code, config=biller_config)

        results = reconcile_settlements(
            SessionLocal,
            service,
            billers,
            settlement_date=args.date,
            fetch=fetch,
            codes=args.biller_codes,
        )

    print(json.dumps([asdict(result) for result in results], indent=2))
    return 1 if not results or any(not result.ok for result in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
