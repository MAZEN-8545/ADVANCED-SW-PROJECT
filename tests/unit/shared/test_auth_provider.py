"""Signed bearer-token provider and settings wiring (A27)."""

import base64
import hashlib
import hmac
import json
import logging
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import SecretStr, ValidationError

from app.payment_processing.contracts import Principal
from app.shared.auth import TokenAuth, build_auth
from app.shared.config import Settings

SECRET = secrets.token_urlsafe(48)
OTHER_SECRET = secrets.token_urlsafe(48)
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _encoded(value: object) -> str:
    return _b64(json.dumps(value, separators=(",", ":")).encode("utf-8"))


def _signed_token(secret: str, payload: object, header: object = None) -> str:
    actual_header = header or {"alg": "HS256", "typ": "JWT"}
    header_part = _encoded(actual_header)
    payload_part = _encoded(payload)
    signing_input = f"{header_part}.{payload_part}".encode("ascii")
    signature = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_part}.{payload_part}.{_b64(signature)}"


def _payload(token: str) -> dict:
    part = token.split(".")[1]
    raw = base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
    return json.loads(raw)


def _valid_payload(**overrides: object) -> dict:
    payload = {
        "sub": str(uuid4()),
        "role": "customer",
        "iat": int(NOW.timestamp()),
        "exp": int((NOW + timedelta(minutes=5)).timestamp()),
        "jti": uuid4().hex,
    }
    payload.update(overrides)
    return payload


def test_issue_and_authenticate_round_trip():
    clock = Clock(NOW)
    auth = TokenAuth(SECRET, ttl_seconds=300, clock=clock)
    account_id = uuid4()

    token = auth.issue(account_id, "customer")

    assert auth.authenticate(token) == Principal(account_id=account_id, role="customer")
    assert token.count(".") == 2
    assert "=" not in token
    assert SECRET not in token
    claims = _payload(token)
    assert claims["sub"] == str(account_id)
    assert claims["role"] == "customer"
    assert claims["exp"] - claims["iat"] == 300


@pytest.mark.parametrize("role", ["customer", "agent", "support", "admin"])
def test_each_allowed_role_round_trips(role):
    auth = TokenAuth(SECRET, ttl_seconds=60, clock=Clock(NOW))
    account_id = uuid4()

    assert auth.authenticate(auth.issue(account_id, role)) == Principal(account_id, role)


def test_token_is_rejected_at_and_after_expiry():
    clock = Clock(NOW)
    auth = TokenAuth(SECRET, ttl_seconds=300, clock=clock)
    token = auth.issue(uuid4(), "customer")

    clock.now = NOW + timedelta(seconds=299)
    assert auth.authenticate(token) is not None

    clock.now = NOW + timedelta(seconds=300)
    assert auth.authenticate(token) is None

    clock.now = NOW + timedelta(seconds=301)
    assert auth.authenticate(token) is None


def test_explicit_issue_time_and_ttl_are_honoured():
    auth = TokenAuth(SECRET, ttl_seconds=300, clock=Clock(NOW))
    past = NOW - timedelta(minutes=10)
    expired = auth.issue(uuid4(), "customer", ttl_seconds=60, now=past)
    fresh = auth.issue(uuid4(), "customer", ttl_seconds=660, now=past)

    assert auth.authenticate(expired) is None
    assert auth.authenticate(fresh) is not None


def test_tampered_payload_and_signature_are_rejected():
    auth = TokenAuth(SECRET, ttl_seconds=300, clock=Clock(NOW))
    token = auth.issue(uuid4(), "customer")
    header, payload, signature = token.split(".")
    claims = _payload(token)
    claims["role"] = "admin"
    tampered_payload = f"{header}.{_encoded(claims)}.{signature}"
    replacement = "A" if signature[-1] != "A" else "B"
    tampered_signature = f"{header}.{payload}.{signature[:-1]}{replacement}"

    assert auth.authenticate(tampered_payload) is None
    assert auth.authenticate(tampered_signature) is None


def test_token_signed_with_another_secret_is_rejected():
    issuer = TokenAuth(OTHER_SECRET, ttl_seconds=300, clock=Clock(NOW))
    verifier = TokenAuth(SECRET, ttl_seconds=300, clock=Clock(NOW))
    token = issuer.issue(uuid4(), "customer")

    assert verifier.authenticate(token) is None


@pytest.mark.parametrize(
    ("overrides", "header"),
    [
        ({"role": "platform"}, None),
        ({"role": "superuser"}, None),
        ({"sub": "not-a-uuid"}, None),
        ({"sub": 123}, None),
        ({"exp": int(NOW.timestamp()) - 1}, None),
        ({"exp": "9999999999"}, None),
        ({"exp": True}, None),
        ({"iat": "yesterday"}, None),
        ({"exp": "missing"}, None),
        ({}, {"alg": "none", "typ": "JWT"}),
        ({}, {"alg": "HS512", "typ": "JWT"}),
        ({}, {"alg": "HS256"}),
        ({}, {"alg": "HS256", "typ": "JWT", "kid": "extra"}),
    ],
    ids=[
        "platform-role",
        "unknown-role",
        "non-uuid-subject",
        "numeric-subject",
        "expired",
        "string-expiry",
        "boolean-expiry",
        "string-issued-at",
        "missing-expiry",
        "alg-none",
        "wrong-alg",
        "missing-typ",
        "extra-header",
    ],
)
def test_signed_token_with_invalid_claims_is_rejected(overrides, header):
    auth = TokenAuth(SECRET, ttl_seconds=300, clock=Clock(NOW))
    payload = _valid_payload()
    if "exp" in overrides and overrides["exp"] == "missing":
        payload.pop("exp")
    else:
        payload.update(overrides)
    token = _signed_token(SECRET, payload, header)

    assert auth.authenticate(token) is None


@pytest.mark.parametrize(
    "token",
    [
        "",
        " ",
        "abc",
        "a.b",
        "a.b.c.d",
        "..",
        "a..b",
        "...",
        "@@@.@@@.@@@",
        "a.b.c",
        "Bearer a.b.c",
        "a.b.c=",
        "a.b.c\n",
        "x" * 5000,
        "é.b.c",
        None,
        123,
    ],
    ids=[
        "empty",
        "blank",
        "single-part",
        "two-parts",
        "four-parts",
        "double-dot",
        "empty-payload",
        "three-dots",
        "non-base64",
        "not-json",
        "bearer-prefix",
        "padding",
        "newline",
        "oversized",
        "non-ascii",
        "none",
        "number",
    ],
)
def test_malformed_tokens_are_rejected_without_raising(token):
    auth = TokenAuth(SECRET, ttl_seconds=300, clock=Clock(NOW))

    assert auth.authenticate(token) is None


def test_secret_is_not_exposed_in_repr_and_failures_do_not_log_credentials(caplog):
    auth = TokenAuth(SecretStr(SECRET), ttl_seconds=300, clock=Clock(NOW))
    token = auth.issue(uuid4(), "customer")

    assert SECRET not in repr(auth)
    assert token not in repr(auth)

    with caplog.at_level(logging.DEBUG):
        assert auth.authenticate(token + "tampered") is None
    assert SECRET not in caplog.text
    assert token not in caplog.text


@pytest.mark.parametrize("secret", ["", "too-short", "x" * 31])
def test_weak_configured_secret_is_rejected(secret):
    with pytest.raises(ValueError, match="secret"):
        TokenAuth(secret)


def test_invalid_issuance_inputs_are_rejected():
    auth = TokenAuth(SECRET, ttl_seconds=300, clock=Clock(NOW))

    with pytest.raises(ValueError, match="account_id"):
        auth.issue("not-a-uuid", "customer")
    with pytest.raises(ValueError, match="role"):
        auth.issue(uuid4(), "platform")
    with pytest.raises(ValueError, match="ttl"):
        auth.issue(uuid4(), "customer", ttl_seconds=0)
    with pytest.raises(ValueError, match="ttl"):
        auth.issue(uuid4(), "customer", ttl_seconds=-1)
    with pytest.raises(ValueError, match="ttl"):
        TokenAuth(SECRET, ttl_seconds=0, clock=Clock(NOW))


def test_build_auth_uses_environment_backed_settings_and_ttl():
    settings = Settings(
        database_url="sqlite://",
        auth_token_secret=SECRET,
        auth_token_ttl_seconds=120,
    )
    assert isinstance(settings.auth_token_secret, SecretStr)
    assert SECRET not in repr(settings)

    auth = build_auth(settings, clock=Clock(NOW))

    assert isinstance(auth, TokenAuth)
    account_id = uuid4()
    token = auth.issue(account_id, "support", now=NOW)
    claims = _payload(token)
    assert claims["exp"] - claims["iat"] == 120
    assert auth.authenticate(token) == Principal(account_id, "support")


def test_build_auth_injects_clock_for_issue_and_expiry():
    clock = Clock(NOW)
    settings = Settings(
        database_url="sqlite://",
        auth_token_secret=SECRET,
        auth_token_ttl_seconds=120,
    )
    auth = build_auth(settings, clock=clock)
    account_id = uuid4()
    token = auth.issue(account_id, "support")

    assert auth.authenticate(token) == Principal(account_id, "support")

    clock.now = NOW + timedelta(seconds=120)

    assert auth.authenticate(token) is None


def test_build_auth_is_none_without_configured_secret():
    assert build_auth(Settings(database_url="sqlite://")) is None


def test_settings_reject_non_positive_token_ttl():
    with pytest.raises(ValidationError):
        Settings(database_url="sqlite://", auth_token_ttl_seconds=0)


def test_build_auth_rejects_weak_configured_secret():
    settings = Settings(database_url="sqlite://", auth_token_secret="short")

    with pytest.raises(ValueError, match="secret"):
        build_auth(settings)
