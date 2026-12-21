"""Password hashing and verification for self-service accounts.

Hashes use the Python standard library's PBKDF2-HMAC-SHA256 so no extra runtime
dependency is needed. Each password gets its own random salt and the encoded value
stores the algorithm, work factor, salt and digest so future migrations can upgrade
the parameters without changing callers. Plaintext passwords are never persisted.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

ALGORITHM = "pbkdf2_sha256"
ITERATIONS = 600_000
SALT_BYTES = 16
DIGEST_BYTES = 32


def hash_password(password: str) -> str:
    """Return a salted, encoded PBKDF2 hash for ``password``."""
    if not password:
        raise ValueError("password must not be empty")
    salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, ITERATIONS, dklen=DIGEST_BYTES
    )
    return "$".join(
        (
            ALGORITHM,
            str(ITERATIONS),
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"),
        )
    )


def verify_password(password: str, encoded: str | None) -> bool:
    """Check ``password`` against an encoded hash; missing/legacy hashes never match."""
    if not password or not encoded:
        return False
    parts = encoded.split("$")
    if len(parts) != 4:
        return False
    algorithm, iterations_text, salt_text, digest_text = parts
    if algorithm != ALGORITHM:
        return False
    try:
        iterations = int(iterations_text)
        salt = base64.b64decode(salt_text, validate=True)
        expected = base64.b64decode(digest_text, validate=True)
    except (TypeError, ValueError):
        return False
    if iterations < 1 or not salt or not expected:
        return False
    actual = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, iterations, dklen=len(expected)
    )
    return hmac.compare_digest(actual, expected)
