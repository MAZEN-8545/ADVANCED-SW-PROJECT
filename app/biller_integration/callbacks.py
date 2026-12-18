"""Biller Integration callback persistence and database-enforced deduplication.

Payment Processing owns the HTTP boundary and the transaction. Its service passes
one SQLAlchemy session here; these helpers never commit or roll back.
"""

import hashlib
import hmac
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.biller_integration.models import BillerCallback

logger = logging.getLogger(__name__)
CALLBACK_SIGNATURE_HEADER = "x-callback-signature"


def sign_callback(secret: str, body: bytes) -> str:
    """Return the lowercase hex HMAC-SHA256 of the exact raw callback body."""
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def verify_callback_signature(secret: str, body: bytes, signature: str) -> bool:
    """Compare a callback signature in constant time; never raise on bad input."""
    if not secret or not signature:
        return False
    expected = sign_callback(secret, body)
    try:
        return hmac.compare_digest(expected, signature)
    except TypeError:
        return False


@dataclass(frozen=True)
class CallbackRecord:
    """Outcome of recording one raw biller callback."""

    inserted: bool
    conflicting_status: bool = False


def record_callback(
    session: Session,
    *,
    biller_code: str,
    external_ref: str,
    paylink_reference: str,
    status: str,
    payload: dict,
) -> CallbackRecord:
    """Insert once using ON CONFLICT, or increment duplicate_count on a duplicate."""
    values = {
        "id": uuid4(),
        "biller": biller_code,
        "external_ref": external_ref,
        "paylink_reference": paylink_reference,
        "status": status,
        "payload": payload,
        "received_at": datetime.now(UTC),
    }
    dialect = session.get_bind().dialect.name
    insert_fn = pg_insert if dialect == "postgresql" else sqlite_insert
    statement = (
        insert_fn(BillerCallback)
        .values(**values)
        .on_conflict_do_nothing(index_elements=[BillerCallback.biller, BillerCallback.external_ref])
        .returning(BillerCallback.id)
    )
    if session.scalar(statement) is not None:
        return CallbackRecord(inserted=True)

    session.execute(
        update(BillerCallback)
        .where(
            BillerCallback.biller == biller_code,
            BillerCallback.external_ref == external_ref,
        )
        .values(duplicate_count=BillerCallback.duplicate_count + 1)
    )
    existing_status = session.scalar(
        select(BillerCallback.status).where(
            BillerCallback.biller == biller_code,
            BillerCallback.external_ref == external_ref,
        )
    )
    if existing_status != status:
        logger.error(
            "Conflicting callback status: external_ref=%s existing=%s received=%s",
            external_ref,
            existing_status,
            status,
        )
        return CallbackRecord(inserted=False, conflicting_status=True)
    logger.info("Duplicate callback ignored: external_ref=%s", external_ref)
    return CallbackRecord(inserted=False)
