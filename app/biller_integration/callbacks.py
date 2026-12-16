"""Biller callback endpoints."""

import logging
from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.biller_integration.models import BillerCallback
from app.biller_integration.schemas import TopUpNetCallback
from app.payment_processing.callback_results import apply_biller_result
from app.shared.db import get_session

router = APIRouter(prefix="/api/callbacks", tags=["biller-callbacks"])
logger = logging.getLogger(__name__)
DbSession = Annotated[Session, Depends(get_session)]


def _record(session: Session, body: TopUpNetCallback, payload: dict) -> bool:
    """Insert once, or increment duplicate_count and return False."""
    values = {
        "id": uuid4(),
        "biller": "TOPUPNET",
        "external_ref": body.biller_reference,
        "paylink_reference": body.paylink_reference,
        "status": body.status,
        "payload": payload,
        "received_at": datetime.now(UTC),
    }
    dialect = session.get_bind().dialect.name
    insert_fn = pg_insert if dialect == "postgresql" else sqlite_insert
    stmt = (
        insert_fn(BillerCallback)
        .values(**values)
        .on_conflict_do_nothing(index_elements=[BillerCallback.biller, BillerCallback.external_ref])
        .returning(BillerCallback.id)
    )
    if session.scalar(stmt) is not None:
        return True
    session.execute(
        update(BillerCallback)
        .where(
            BillerCallback.biller == "TOPUPNET",
            BillerCallback.external_ref == body.biller_reference,
        )
        .values(duplicate_count=BillerCallback.duplicate_count + 1)
    )
    existing = session.scalar(
        select(BillerCallback).where(
            BillerCallback.biller == "TOPUPNET",
            BillerCallback.external_ref == body.biller_reference,
        )
    )
    if existing and existing.status != body.status:
        logger.error(
            "Conflicting callback status: external_ref=%s existing=%s received=%s",
            body.biller_reference,
            existing.status,
            body.status,
        )
    else:
        logger.info("Duplicate callback ignored: external_ref=%s", body.biller_reference)
    return False


@router.post("/topupnet")
async def topupnet_callback(
    body: TopUpNetCallback, request: Request, session: DbSession
) -> dict[str, str]:
    """Record a callback once and apply it in the same transaction."""
    payload = await request.json()
    if not _record(session, body, payload):
        session.commit()
        return {"result": "DUPLICATE_IGNORED"}
    try:
        applied = apply_biller_result(
            session,
            payment_ref=body.paylink_reference,
            success=body.status == "SUCCESS",
            biller_ref=body.biller_reference,
            error_code=body.error_code,
            reason=body.message,
        )
    except Exception:
        session.rollback()
        raise
    session.commit()
    if not applied:
        logger.warning("Callback payment not found: ref=%s", body.paylink_reference)
        return {"result": "RECORDED_PAYMENT_NOT_FOUND"}
    return {"result": "APPLIED"}
