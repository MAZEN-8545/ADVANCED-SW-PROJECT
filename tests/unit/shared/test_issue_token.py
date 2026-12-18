"""Operator token script for staff/admin principals (A27)."""

from uuid import uuid4

import pytest

from app.shared.auth import TokenAuth
from app.shared.config import Settings
from scripts.issue_token import main, mint_token

SECRET = "unit-test-secret-that-is-at-least-32-characters-long"


def test_mint_token_uses_configured_secret_and_role():
    account_id = uuid4()
    settings = Settings(auth_token_secret=SECRET, auth_token_ttl_seconds=300)

    token = mint_token("admin", account_id=account_id, ttl_seconds=60, settings=settings)

    principal = TokenAuth(SECRET, ttl_seconds=60).authenticate(token)
    assert principal is not None
    assert principal.account_id == account_id
    assert principal.role == "admin"


def test_mint_token_rejects_missing_secret():
    settings = Settings(auth_token_secret=None)

    with pytest.raises(ValueError, match="AUTH_TOKEN_SECRET"):
        mint_token("support", settings=settings)


def test_cli_prints_a_usable_token(monkeypatch, capsys):
    monkeypatch.setenv("AUTH_TOKEN_SECRET", SECRET)
    monkeypatch.setenv("AUTH_TOKEN_TTL_SECONDS", "300")
    account_id = uuid4()

    assert main(["--role", "support", "--account-id", str(account_id)]) == 0

    token = capsys.readouterr().out.strip()
    principal = TokenAuth(SECRET, ttl_seconds=300).authenticate(token)
    assert principal is not None
    assert principal.account_id == account_id
    assert principal.role == "support"


def test_cli_without_secret_exits_with_error(monkeypatch, capsys):
    monkeypatch.delenv("AUTH_TOKEN_SECRET", raising=False)

    with pytest.raises(SystemExit) as raised:
        main(["--role", "admin"])

    assert raised.value.code == 2
    assert "AUTH_TOKEN_SECRET" in capsys.readouterr().err
