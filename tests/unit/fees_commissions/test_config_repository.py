"""Database-backed fee configuration repository (Slice F, FR-24).

The repository owns persistence only: it never commits, and the caller keeps the
transaction boundary. The full rules document is stored as one JSON payload so a
60-second cache can read one atomic row.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.fees_commissions.config import (
    CommissionRule,
    FeesRules,
    FixedRule,
    PercentageRule,
    PromotionRule,
    TierConfig,
    TieredRule,
)
from app.fees_commissions.models import FeeConfig, FeeConfigAudit
from app.fees_commissions.repository import FeeConfigRepository

ACTOR = uuid4()
REASON = "quarterly review"


def _rules(
    *,
    fixed: Decimal = Decimal("3.10"),
    commission: Decimal = Decimal("0.35"),
) -> FeesRules:
    return FeesRules(
        fees={
            "electricity": FixedRule(type="fixed", amount=fixed),
            "mobile_topup": PercentageRule(
                type="percentage",
                rate=Decimal("0.020"),
                minimum=Decimal("1.00"),
            ),
            "internet": TieredRule(
                type="tiered",
                tiers=(
                    TierConfig(up_to=Decimal("200.00"), fee=Decimal("2.00")),
                    TierConfig(above=Decimal("200.00"), fee=Decimal("4.00")),
                ),
            ),
        },
        promotion=PromotionRule(
            biller="ELECTROCO",
            start_date=date(2026, 12, 13),
            end_date=date(2026, 12, 15),
        ),
        commission=CommissionRule(agent_share_of_fee=commission),
    )


def _save(
    session,
    repository: FeeConfigRepository,
    rules: FeesRules,
    *,
    action: str = "CONFIG_REPLACED",
) -> FeesRules:
    return repository.save(
        session,
        rules,
        actor=ACTOR,
        reason=REASON,
        action=action,
    )


def _replace_fee(
    current: FeesRules,
    key: str,
    rule: FixedRule | PercentageRule | TieredRule,
) -> FeesRules:
    return FeesRules(
        fees={**current.fees, key: rule},
        promotion=current.promotion,
        commission=current.commission,
    )


class TestLoading:
    def test_empty_database_falls_back_to_yaml_defaults(self, db_session):
        repository = FeeConfigRepository()

        loaded = repository.load(db_session)

        assert loaded == FeesRules.load()
        assert db_session.get(FeeConfig, 1) is None
        assert db_session.scalars(select(FeeConfigAudit)).all() == []

    def test_first_save_creates_the_singleton_row(self, db_session):
        repository = FeeConfigRepository()

        _save(db_session, repository, _rules())

        row = db_session.get(FeeConfig, 1)
        assert row is not None
        assert row.id == 1
        assert row.version == 1
        assert row.updated_by == ACTOR
        assert row.updated_at is not None

    def test_save_and_load_round_trip_the_whole_document(self, db_session):
        repository = FeeConfigRepository()
        rules = _rules()

        _save(db_session, repository, rules)
        loaded = repository.load(db_session)

        assert loaded == rules
        assert isinstance(loaded.commission.agent_share_of_fee, Decimal)
        assert loaded.commission.agent_share_of_fee == Decimal("0.35")
        assert loaded.promotion_window() is not None

    def test_second_save_increments_the_version(self, db_session):
        repository = FeeConfigRepository()

        _save(db_session, repository, _rules())
        _save(db_session, repository, _rules(fixed=Decimal("4.00")))

        row = db_session.get(FeeConfig, 1)
        assert row is not None
        assert row.version == 2
        assert repository.load(db_session).fees["electricity"].amount == Decimal("4.00")

    def test_corrupt_payload_fails_loudly(self, db_session):
        db_session.add(
            FeeConfig(
                id=1,
                version=1,
                payload={"fees": "not-a-mapping"},
                updated_at=datetime.now(UTC),
                updated_by=None,
            )
        )
        db_session.flush()

        with pytest.raises(ValidationError):
            FeeConfigRepository().load(db_session)

    def test_repository_never_commits(self, db_session):
        repository = FeeConfigRepository()

        _save(db_session, repository, _rules())
        db_session.rollback()

        assert db_session.get(FeeConfig, 1) is None
        assert db_session.scalars(select(FeeConfigAudit)).all() == []


class TestAudit:
    def test_each_save_appends_actor_reason_versions_and_before_after(self, db_session):
        repository = FeeConfigRepository()
        first_rules = _rules()
        second_rules = _rules(fixed=Decimal("5.00"))

        _save(db_session, repository, first_rules, action="FEE_RULE_CHANGED")
        _save(db_session, repository, second_rules, action="CONFIG_REPLACED")

        audits = db_session.scalars(select(FeeConfigAudit).order_by(FeeConfigAudit.version)).all()

        assert len(audits) == 2
        first, second = audits
        assert first.version == 1
        assert first.previous_payload is None
        assert FeesRules.model_validate(first.payload) == first_rules

        assert second.version == 2
        assert second.changed_by == ACTOR
        assert second.changed_at is not None
        assert second.action == "CONFIG_REPLACED"
        assert second.reason == REASON
        assert second.previous_payload == first.payload
        assert FeesRules.model_validate(second.payload) == second_rules


class TestAtomicUpdate:
    def test_first_update_creates_version_one_and_audit(self, db_session):
        repository = FeeConfigRepository(defaults=_rules())

        updated = repository.update(
            db_session,
            lambda current: _replace_fee(
                current,
                "electricity",
                FixedRule(type="fixed", amount=Decimal("3.00")),
            ),
            actor=ACTOR,
            reason=REASON,
            action="FEE_RULE_CHANGED",
        )

        row = db_session.get(FeeConfig, 1)
        assert row is not None
        assert row.version == 1
        audit = db_session.scalars(select(FeeConfigAudit)).one()
        assert audit.version == 1
        assert audit.previous_payload is None
        assert FeesRules.model_validate(audit.payload) == updated

    def test_update_preserves_unmodified_fields(self, db_session):
        repository = FeeConfigRepository(defaults=_rules())
        seed = _rules()
        _save(db_session, repository, seed)

        repository.update(
            db_session,
            lambda current: _replace_fee(
                current,
                "electricity",
                FixedRule(type="fixed", amount=Decimal("3.00")),
            ),
            actor=ACTOR,
            reason=REASON,
            action="FEE_RULE_CHANGED",
        )

        row = db_session.get(FeeConfig, 1)
        assert row is not None
        assert row.version == 2
        stored = FeesRules.model_validate(row.payload)
        assert stored.fees["electricity"].amount == Decimal("3.00")
        assert stored.fees["mobile_topup"] == seed.fees["mobile_topup"]
        assert stored.fees["internet"] == seed.fees["internet"]
        assert stored.promotion == seed.promotion
        assert stored.commission == seed.commission

    def test_two_updates_keep_both_changes_and_the_audit_chain(self, db_session):
        repository = FeeConfigRepository(defaults=_rules())
        _save(db_session, repository, _rules())

        repository.update(
            db_session,
            lambda current: _replace_fee(
                current,
                "electricity",
                FixedRule(type="fixed", amount=Decimal("3.00")),
            ),
            actor=ACTOR,
            reason="electricity change",
            action="FEE_RULE_CHANGED",
        )
        repository.update(
            db_session,
            lambda current: _replace_fee(
                current,
                "water",
                FixedRule(type="fixed", amount=Decimal("4.00")),
            ),
            actor=ACTOR,
            reason="water change",
            action="FEE_RULE_CHANGED",
        )

        row = db_session.get(FeeConfig, 1)
        assert row is not None
        assert row.version == 3
        stored = FeesRules.model_validate(row.payload)
        assert stored.fees["electricity"].amount == Decimal("3.00")
        assert stored.fees["water"].amount == Decimal("4.00")

        audits = db_session.scalars(select(FeeConfigAudit).order_by(FeeConfigAudit.version)).all()
        assert [audit.version for audit in audits] == [1, 2, 3]
        assert audits[0].previous_payload is None
        assert audits[1].previous_payload == audits[0].payload
        assert audits[2].previous_payload == audits[1].payload
