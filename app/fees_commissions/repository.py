"""Persistence for the fee configuration document (Slice F, FR-24).

The repository never commits: the caller owns the transaction, matching the
wallet and payment adapters. Updates read with ``SELECT ... FOR UPDATE`` on
PostgreSQL so concurrent admins cannot overwrite each other silently.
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

from .config import FeesRules
from .models import FeeConfig, FeeConfigAudit


class FeeConfigRepository:
    """Load and save the singleton ``fee_config`` row plus its audit trail."""

    def __init__(self, defaults: FeesRules | None = None) -> None:
        self._defaults = defaults if defaults is not None else FeesRules.load()

    def load(self, session: Session) -> FeesRules:
        """Return the database document, or the configured defaults when absent."""
        row = session.get(FeeConfig, 1)
        if row is None:
            return self._defaults
        return FeesRules.model_validate(row.payload)

    def update(
        self,
        session: Session,
        mutate: Callable[[FeesRules], FeesRules],
        *,
        actor: UUID | None,
        reason: str,
        action: str,
    ) -> FeesRules:
        """Lock the document, apply ``mutate`` and persist one version.

        Existing rows are read with ``SELECT ... FOR UPDATE``. An empty table is
        bootstrapped with ``INSERT ... ON CONFLICT DO NOTHING`` so two first
        updates cannot both claim version 1 or overwrite each other. This is the
        only merge path: there is deliberately no unlocked read-then-save helper,
        because an empty table has no row to lock.
        """
        row = self._row_for_update(session)
        if row is None:
            rules = mutate(self._defaults)
            now = datetime.now(UTC)
            if self._insert_first(session, rules, actor=actor, now=now):
                self._append_audit(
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
                raise RuntimeError("fee_config bootstrap conflict did not produce a row")

        previous_payload = row.payload
        version = row.version + 1
        rules = mutate(FeesRules.model_validate(previous_payload))
        now = datetime.now(UTC)
        row.version = version
        row.payload = rules.model_dump(mode="json")
        row.updated_at = now
        row.updated_by = actor
        self._append_audit(
            session,
            rules,
            version=version,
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
        rules: FeesRules,
        *,
        actor: UUID | None,
        now: datetime,
    ) -> bool:
        """Insert the first version iff the singleton row is still absent."""
        values = {
            "id": 1,
            "version": 1,
            "payload": rules.model_dump(mode="json"),
            "updated_at": now,
            "updated_by": actor,
        }
        dialect = session.get_bind().dialect.name
        if dialect == "postgresql":
            statement = postgresql_insert(FeeConfig).values(**values)
        elif dialect == "sqlite":
            statement = sqlite_insert(FeeConfig).values(**values)
        else:
            raise RuntimeError(f"unsupported database dialect for fee-config updates: {dialect}")

        statement = statement.on_conflict_do_nothing(index_elements=[FeeConfig.id]).returning(
            FeeConfig.id
        )
        return session.execute(statement).scalar_one_or_none() is not None

    def _append_audit(
        self,
        session: Session,
        rules: FeesRules,
        *,
        version: int,
        previous_payload: dict | None,
        actor: UUID | None,
        reason: str,
        action: str,
        changed_at: datetime,
    ) -> None:
        payload = rules.model_dump(mode="json")
        session.add(
            FeeConfigAudit(
                changed_at=changed_at,
                changed_by=actor,
                action=action,
                reason=reason,
                version=version,
                payload=payload,
                previous_payload=previous_payload,
            )
        )
        self._record_shared_audit(
            session,
            actor=actor,
            action=action,
            reason=reason,
            version=version,
            payload=payload,
            previous_payload=previous_payload,
            changed_at=changed_at,
        )

    def save(
        self,
        session: Session,
        rules: FeesRules,
        *,
        actor: UUID | None,
        reason: str,
        action: str,
    ) -> FeesRules:
        """Upsert the document and append one audit row; never commit."""
        row = self._row_for_update(session)
        previous_payload = None if row is None else row.payload
        version = 1 if row is None else row.version + 1
        payload = rules.model_dump(mode="json")
        now = datetime.now(UTC)

        if row is None:
            row = FeeConfig(
                id=1,
                version=version,
                payload=payload,
                updated_at=now,
                updated_by=actor,
            )
            session.add(row)
        else:
            row.version = version
            row.payload = payload
            row.updated_at = now
            row.updated_by = actor

        session.add(
            FeeConfigAudit(
                changed_at=now,
                changed_by=actor,
                action=action,
                reason=reason,
                version=version,
                payload=payload,
                previous_payload=previous_payload,
            )
        )
        self._record_shared_audit(
            session,
            actor=actor,
            action=action,
            reason=reason,
            version=version,
            payload=payload,
            previous_payload=previous_payload,
            changed_at=now,
        )
        session.flush()
        return rules

    @staticmethod
    def _record_shared_audit(
        session: Session,
        *,
        actor: UUID | None,
        action: str,
        reason: str,
        version: int,
        payload: dict,
        previous_payload: dict | None,
        changed_at: datetime,
    ) -> None:
        record_audit(
            session,
            actor_id=actor,
            actor_role="admin" if actor is not None else "system",
            action=action,
            reason=reason,
            object_type="fee_config",
            object_id="1",
            details={
                "version": version,
                "payload": payload,
                "previous_payload": previous_payload,
            },
            occurred_at=changed_at,
        )

    def _row_for_update(self, session: Session) -> FeeConfig | None:
        return session.scalars(
            select(FeeConfig).where(FeeConfig.id == 1).with_for_update()
        ).one_or_none()
