#!/usr/bin/env python3
"""Mint a signed PayLink bearer token for staff/admin demos and operations.

Customers and agents obtain their own tokens from ``POST /auth/token``. Admin and
support accounts have no self-service registration route, so an operator mints
their tokens here with the same ``AUTH_TOKEN_SECRET`` configured on the API.

Usage:
    AUTH_TOKEN_SECRET=... python scripts/issue_token.py --role admin
    python scripts/issue_token.py --role support --account-id <uuid>
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.shared.auth import ALLOWED_ROLES, build_auth  # noqa: E402
from app.shared.config import Settings  # noqa: E402


def mint_token(
    role: str,
    *,
    account_id: UUID | None = None,
    ttl_seconds: int | None = None,
    settings: Settings | None = None,
) -> str:
    """Return a signed token for ``account_id`` and ``role`` using configured settings."""
    auth = build_auth(settings if settings is not None else Settings())
    if auth is None:
        raise ValueError("AUTH_TOKEN_SECRET must be configured (at least 32 characters)")
    return auth.issue(account_id or uuid4(), role, ttl_seconds=ttl_seconds)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mint a PayLink bearer token")
    parser.add_argument("--role", required=True, choices=sorted(ALLOWED_ROLES))
    parser.add_argument("--account-id", type=UUID, default=None)
    parser.add_argument("--ttl-seconds", type=int, default=None)
    args = parser.parse_args(argv)
    try:
        token = mint_token(
            args.role,
            account_id=args.account_id,
            ttl_seconds=args.ttl_seconds,
        )
    except ValueError as error:
        parser.error(str(error))
    print(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
