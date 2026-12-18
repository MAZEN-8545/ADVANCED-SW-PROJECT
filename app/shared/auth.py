"""Signed bearer-token provider and shared HTTP authorization dependencies (A27).

The provider implements the existing ``AuthPort`` seam without external crypto
dependencies: compact HMAC-SHA256 signed tokens with a strict header, issuer/expiry
claims and defensive parsing. Secrets come only from injected settings or explicit
composition-root injection; no default secret exists and credentials are never logged.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr

from app.payment_processing.contracts import AuthPort, Principal
from app.shared.config import Settings

ALLOWED_ROLES = frozenset({"customer", "agent", "support", "admin"})
STAFF_ROLES = frozenset({"support", "admin"})
TOKEN_HEADER = {"alg": "HS256", "typ": "JWT"}
MAX_TOKEN_LENGTH = 4096
_SEGMENT = re.compile(r"^[A-Za-z0-9_-]+$")


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64decode(segment: str) -> bytes:
    if not _SEGMENT.fullmatch(segment):
        raise ValueError("invalid token segment")
    padded = segment + "=" * (-len(segment) % 4)
    return base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)


def _encode_json(value: object) -> str:
    raw = json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return _b64encode(raw)


class TokenAuth:
    """HMAC-SHA256 signed expiring bearer-token provider implementing ``AuthPort``."""

    def __init__(
        self,
        secret: str | SecretStr,
        ttl_seconds: int = 300,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        if not isinstance(ttl_seconds, int) or isinstance(ttl_seconds, bool) or ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be a positive integer")
        if isinstance(secret, SecretStr):
            raw_secret = secret.get_secret_value()
        elif isinstance(secret, str):
            raw_secret = secret
        else:
            raise ValueError("secret must be a string")
        if len(raw_secret) < 32:
            raise ValueError("secret must be at least 32 characters")
        if not callable(clock):
            raise ValueError("clock must be callable")
        self._secret = raw_secret.encode("utf-8")
        self.ttl_seconds = ttl_seconds
        self._clock = clock

    def __repr__(self) -> str:
        return f"TokenAuth(ttl_seconds={self.ttl_seconds})"

    def issue(
        self,
        account_id: UUID,
        role: str,
        *,
        ttl_seconds: int | None = None,
        now: datetime | None = None,
    ) -> str:
        """Mint an expiring token for a Principal identity and role."""
        if not isinstance(account_id, UUID):
            raise ValueError("account_id must be a UUID")
        if not isinstance(role, str) or role not in ALLOWED_ROLES:
            raise ValueError("role must be customer, agent, support or admin")
        ttl = self.ttl_seconds if ttl_seconds is None else ttl_seconds
        if not isinstance(ttl, int) or isinstance(ttl, bool) or ttl <= 0:
            raise ValueError("ttl_seconds must be a positive integer")
        issued_at = now if now is not None else self._clock()
        if not isinstance(issued_at, datetime):
            raise ValueError("now must be a datetime")
        if issued_at.tzinfo is None:
            issued_at = issued_at.replace(tzinfo=UTC)
        issued_ts = int(issued_at.timestamp())
        header_part = _encode_json(TOKEN_HEADER)
        payload_part = _encode_json(
            {
                "sub": str(account_id),
                "role": role,
                "iat": issued_ts,
                "exp": issued_ts + ttl,
                "jti": uuid4().hex,
            }
        )
        signing_input = f"{header_part}.{payload_part}".encode("ascii")
        signature = hmac.new(self._secret, signing_input, hashlib.sha256).digest()
        return f"{header_part}.{payload_part}.{_b64encode(signature)}"

    def authenticate(self, token: str) -> Principal | None:
        """Validate signature, header, claims and expiry; return None for any bad token."""
        if not isinstance(token, str):
            return None
        try:
            return self._authenticate(token)
        except Exception:
            return None

    def _authenticate(self, token: str) -> Principal | None:
        if not token or len(token) > MAX_TOKEN_LENGTH:
            return None
        try:
            token.encode("ascii")
        except UnicodeEncodeError:
            return None
        parts = token.split(".")
        if len(parts) != 3 or not all(_SEGMENT.fullmatch(part) for part in parts):
            return None
        header_part, payload_part, signature_part = parts

        header = json.loads(_b64decode(header_part))
        if not isinstance(header, dict) or header != TOKEN_HEADER:
            return None

        expected_signature = _b64encode(
            hmac.new(
                self._secret,
                f"{header_part}.{payload_part}".encode("ascii"),
                hashlib.sha256,
            ).digest()
        )
        if not hmac.compare_digest(expected_signature, signature_part):
            return None

        claims = json.loads(_b64decode(payload_part))
        if not isinstance(claims, dict):
            return None
        subject = claims.get("sub")
        role = claims.get("role")
        issued_at = claims.get("iat")
        expires_at = claims.get("exp")
        if not isinstance(subject, str) or not isinstance(role, str) or role not in ALLOWED_ROLES:
            return None
        if type(issued_at) is not int or type(expires_at) is not int:
            return None
        if "jti" in claims and (not isinstance(claims["jti"], str) or not claims["jti"]):
            return None
        try:
            account_id = UUID(subject)
        except (AttributeError, TypeError, ValueError):
            return None

        now = self._clock()
        if not isinstance(now, datetime):
            return None
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        if now.timestamp() >= expires_at:
            return None
        return Principal(account_id=account_id, role=role)


def build_auth(
    settings: Settings,
    *,
    clock: Callable[[], datetime] = _utc_now,
) -> TokenAuth | None:
    """Build the concrete provider when a secret is configured; otherwise leave the seam open."""
    secret = settings.auth_token_secret
    if secret is None:
        return None
    value = secret.get_secret_value() if isinstance(secret, SecretStr) else secret
    return TokenAuth(value, ttl_seconds=settings.auth_token_ttl_seconds, clock=clock)


bearer = HTTPBearer(auto_error=False)


def get_auth(request: Request) -> AuthPort:
    auth = getattr(request.app.state, "auth", None)
    if auth is None:
        raise HTTPException(503, "authentication is not configured")
    return auth


def get_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    auth: Annotated[AuthPort, Depends(get_auth)],
) -> Principal:
    principal = auth.authenticate(credentials.credentials) if credentials else None
    if principal is None:
        raise HTTPException(401, "authentication required", headers={"WWW-Authenticate": "Bearer"})
    return principal


def payer_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role not in {"customer", "agent"}:
        raise HTTPException(403, "payer role required")
    return principal


def admin_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role != "admin":
        raise HTTPException(403, "admin role required")
    return principal


def support_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role != "support":
        raise HTTPException(403, "support role required")
    return principal


def staff_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role not in STAFF_ROLES:
        raise HTTPException(403, "staff role required")
    return principal


def agent_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role != "agent":
        raise HTTPException(403, "agent role required")
    return principal


def customer_only(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
    if principal.role != "customer":
        raise HTTPException(403, "customer role required")
    return principal


Caller = Annotated[Principal, Depends(get_principal)]
Payer = Annotated[Principal, Depends(payer_only)]
Admin = Annotated[Principal, Depends(admin_only)]
Support = Annotated[Principal, Depends(support_only)]
Staff = Annotated[Principal, Depends(staff_only)]
AgentPayer = Annotated[Principal, Depends(agent_only)]
Customer = Annotated[Principal, Depends(customer_only)]
