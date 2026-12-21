"""Administrative account provisioning and authentication helpers."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.shared.audit import record_audit
from app.shared.passwords import hash_password, verify_password

from .models import AdminAccount, AdminRole

USERNAME_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{2,63}$")
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128


class AdminAccountError(ValueError):
    """Base error for administrative account operations."""


class InvalidAdminUsernameError(AdminAccountError):
    pass


class InvalidAdminPasswordError(AdminAccountError):
    pass


class AdminUsernameExistsError(AdminAccountError):
    pass


def normalize_username(username: str) -> str:
    return username.strip().lower()


def validate_username(username: str) -> str:
    normalized = normalize_username(username)
    if not USERNAME_PATTERN.fullmatch(normalized):
        raise InvalidAdminUsernameError(
            "username must be 3-64 characters using letters, digits, '.', '_' or '-'"
        )
    return normalized


def validate_password(password: str) -> str:
    if not isinstance(password, str) or not (
        PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH
    ):
        raise InvalidAdminPasswordError(
            f"password must be {PASSWORD_MIN_LENGTH}-{PASSWORD_MAX_LENGTH} characters"
        )
    return password


def find_admin(session: Session, account_id) -> AdminAccount | None:
    return session.get(AdminAccount, account_id)


def find_admin_by_username(session: Session, username: str) -> AdminAccount | None:
    normalized = normalize_username(username)
    return session.scalar(select(AdminAccount).where(AdminAccount.username == normalized))


def authenticate_admin(
    session: Session,
    username: str,
    password: str,
    *,
    now: datetime | None = None,
) -> AdminAccount | None:
    """Return an active staff account only when the password matches exactly."""
    account = find_admin_by_username(session, username)
    if account is None or not account.active:
        return None
    if not verify_password(password, account.password_hash):
        return None
    account.last_login_at = now or datetime.now(UTC)
    return account


def provision_admin(
    session: Session,
    *,
    username: str,
    password: str,
    display_name: str | None = None,
    role: str | AdminRole = AdminRole.ADMIN,
    update: bool = False,
    actor_id=None,
    actor_role: str = "system",
) -> tuple[AdminAccount, bool]:
    """Create or update one staff account without ever storing plaintext.

    Returns ``(account, created)``. Existing usernames are rejected unless ``update``
    is explicitly requested, which makes the script safe to re-run for password reset.
    """
    normalized = validate_username(username)
    validate_password(password)
    try:
        resolved_role = role if isinstance(role, AdminRole) else AdminRole(str(role).upper())
    except ValueError as error:
        raise AdminAccountError("role must be admin or support") from error
    name = (display_name or normalized).strip() or normalized
    if len(name) > 100:
        raise AdminAccountError("display name must be at most 100 characters")

    account = find_admin_by_username(session, normalized)
    created = account is None
    if created:
        account = AdminAccount(
            username=normalized,
            display_name=name,
            password_hash=hash_password(password),
            role=resolved_role,
            active=True,
        )
        session.add(account)
    elif not update:
        raise AdminUsernameExistsError(f"admin username {normalized!r} already exists")
    else:
        account.display_name = name
        account.password_hash = hash_password(password)
        account.role = resolved_role
        account.active = True
        account.updated_at = datetime.now(UTC)

    session.flush()
    record_audit(
        session,
        actor_id=actor_id,
        actor_role=actor_role,
        action="ADMIN_ACCOUNT_CREATED" if created else "ADMIN_ACCOUNT_UPDATED",
        object_type="admin_account",
        object_id=account.id,
        details={"username": account.username, "role": account.role.value},
    )
    return account, created
