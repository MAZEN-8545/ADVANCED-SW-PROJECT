"""Persistence for the singleton runtime fraud configuration (FR-24).

Never commits: the caller owns the transaction. Updates lock the singleton row and
append a shared audit entry in that same transaction.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.shared.audit import record_audit

from .config import FraudRules
from .models import FraudConfig


class FraudConfigRepository:
    """Load and save the singleton ``fraud_config`` row."""

    def __init__(self, defaults: FraudRules | None = None) -> None:
        self._defaults = defaults if defaults is not None else FraudRules.load()

    def load(self, session: Session) -> FraudRules:
        row = session.get(FraudConfig, 1)
        if row is None:
            return self._defaults
        return FraudRules.model_validate(row.payload)

    def update(
        self,
        session: Session,
        mutate: Callable[[FraudRules], FraudRules],
        *,
        actor: UUID | None,
        reason: str,
        action: str,
    ) -> FraudRules:
        row = self._row_for_update(session)
        if row is None:
            rules = mutate(self._defaults)
            now = datetime.now(UTC)
            if self._insert_first(session, rules, actor=actor, now=now):
                self._audit(
                    session,
                    rules,
                    version=1,
                    previous_payload=None,
                    actor=actor,
                    reason=reason,
                    action=action,
                    changed_at=now,
                )
                session.flush()
                return rules
            row = self._row_for_update(session)
            if row is None:
                raise RuntimeError("fraud_config bootstrap conflict did not produce a row")

        previous_payload = row.payload
        rules = mutate(FraudRules.model_validate(previous_payload))
        now = datetime.now(UTC)
        row.version += 1
        row.payload = rules.model_dump(mode="json")
        row.updated_at = now
        row.updated_by = actor
        self._audit(
            session,
            rules,
            version=row.version,
            previous_payload=previous_payload,
            actor=actor,
            reason=reason,
            action=action,
            changed_at=now,
        )
        session.flush()
        return rules

    def _insert_first(
        self,
        session: Session,
        rules: FraudRules,
        *,
        actor: UUID | None,
        now: datetime,
    ) -> bool:
        values = {
            "id": 1,
            "version": 1,
            "payload": rules.model_dump(mode="json"),
            "updated_at": now,
            "updated_by": actor,
        }
        dialect = session.get_bind().dialect.name
        if dialect == "postgresql":
            statement = postgresql_insert(FraudConfig).values(**values)
        elif dialect == "sqlite":
            statement = sqlite_insert(FraudConfig).values(**values)
        else:
            raise RuntimeError(f"unsupported database dialect for fraud configuration: {dialect}")
        statement = statement.on_conflict_do_nothing(index_elements=[FraudConfig.id]).returning(
            FraudConfig.id
        )
        return session.execute(statement).scalar_one_or_none() is not None

    @staticmethod
    def _audit(
        session: Session,
        rules: FraudRules,
        *,
        version: int,
        previous_payload: dict | None,
        actor: UUID | None,
        reason: str,
        action: str,
        changed_at: datetime,
    ) -> None:
        record_audit(
            session,
            actor_id=actor,
            actor_role="admin" if actor is not None else "system",
            action=action,
            reason=reason,
            object_type="fraud_config",
            object_id="1",
            details={
                "version": version,
                "payload": rules.model_dump(mode="json"),
                "previous_payload": previous_payload,
            },
            occurred_at=changed_at,
        )

    def _row_for_update(self, session: Session) -> FraudConfig | None:
        return session.scalars(
            select(FraudConfig).where(FraudConfig.id == 1).with_for_update()
        ).one_or_none()
