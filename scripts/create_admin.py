#!/usr/bin/env python3
"""Provision the first local Admin Portal account.

There is deliberately no public admin registration endpoint. An operator with database
access runs this script after applying the migrations. Passwords are read interactively
(or from a named environment variable) and only a PBKDF2 hash is stored.

Examples:
    python scripts/create_admin.py --display-name "Local Admin"
    PAYLINK_ADMIN_PASSWORD='choose-a-strong-password' \
        python scripts/create_admin.py --username support1 --role support \
        --password-env PAYLINK_ADMIN_PASSWORD

Use ``--update`` only to reset an existing account's password or role. The script never
prints the password or its hash and never applies migrations automatically.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.admin.models import AdminRole  # noqa: E402
from app.admin.service import (  # noqa: E402
    AdminAccountError,
    InvalidAdminPasswordError,
    provision_admin,
)
from app.shared.db import SessionLocal  # noqa: E402


def _read_password(args: argparse.Namespace) -> str:
    if args.password_env:
        value = os.environ.get(args.password_env)
        if not value:
            raise InvalidAdminPasswordError(
                f"environment variable {args.password_env!r} is empty or unset"
            )
        return value
    if sys.stdin.isatty():
        first = getpass.getpass("Admin password: ")
        second = getpass.getpass("Confirm admin password: ")
        if first != second:
            raise InvalidAdminPasswordError("passwords do not match")
        return first
    value = sys.stdin.readline().rstrip("\n")
    if not value:
        raise InvalidAdminPasswordError("no password was provided on stdin")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Provision a PayLink Admin Portal account")
    parser.add_argument(
        "--username",
        default="admin",
        help="Login username (3-64 characters; defaults to 'admin')",
    )
    parser.add_argument("--display-name", default=None, help="Name shown in the Admin Portal")
    parser.add_argument(
        "--role",
        choices=("admin", "support"),
        default="admin",
        help=(
            "admin can use every Admin Portal page; "
            "support can review payments and approve refunds"
        ),
    )
    parser.add_argument(
        "--password-env",
        default=None,
        metavar="VAR",
        help="Read the password from this environment variable instead of prompting",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="Reset an existing username's password/role instead of rejecting it",
    )
    args = parser.parse_args(argv)

    try:
        password = _read_password(args)
        with SessionLocal() as session:
            account, created = provision_admin(
                session,
                username=args.username,
                password=password,
                display_name=args.display_name,
                role=AdminRole.ADMIN if args.role == "admin" else AdminRole.SUPPORT,
                update=args.update,
            )
            session.commit()
            print(
                f"{'Created' if created else 'Updated'} {account.role.value.lower()} "
                f"account {account.username!r} ({account.id})."
            )
            print("Sign in at /admin/login with this username and the password you entered.")
    except AdminAccountError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    except Exception as error:  # database/schema problems are operator-actionable
        print(f"error: {error}", file=sys.stderr)
        print("Check DATABASE_URL and apply migrations before provisioning.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
