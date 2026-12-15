"""DB-backed fee configuration through the FeesPort adapter (Slice F, FR-24).

``ConfiguredFeeService`` reads through the cache for every quote and exposes the
admin update methods. Settlement posting is covered in ``test_settlement.py``.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.fees_commissions.cache import FeeConfigCache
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
from app.fees_commissions.service import ConfiguredFeeService
from app.payment_processing.contracts import PayableService, PaymentFee, Principal

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
ADMIN = uuid4()
REASON = "admin change"
AGENT = Principal(account_id=uuid4(), role="agent")
CUSTOMER = Principal(account_id=uuid4(), role="customer")


class FakeClock:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _RecordingLedger:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def post_fee_income(self, session, reference, amount):
        self.calls.append(("fee_income", reference, amount))

    def pay_commission(self, session, agent, reference, amount):
        self.calls.append(("commission", agent, reference, amount))

    def reverse_fee_income(self, session, reference, amount):
        self.calls.append(("fee_income_reversal", reference, amount))

    def reverse_commission(self, session, agent, reference, amount):
        self.calls.append(("commission_reversal", agent, reference, amount))


def _rules(
    *,
    fixed: str = "2.50",
    commission: str = "0.40",
    promotion: PromotionRule | None = None,
) -> FeesRules:
    return FeesRules(
        fees={
            "electricity": FixedRule(type="fixed", amount=Decimal(fixed)),
            "mobile_topup": PercentageRule(
                type="percentage",
                rate=Decimal("0.015"),
                minimum=Decimal("1.00"),
            ),
        },
        promotion=promotion or PromotionRule(),
        commission=CommissionRule(agent_share_of_fee=Decimal(commission)),
    )


def _configured(
    *,
    defaults: FeesRules | None = None,
    now: datetime = NOW,
    ledger=None,
) -> tuple[ConfiguredFeeService, FeeConfigRepository, FakeClock]:
    clock = FakeClock()
    repository = FeeConfigRepository(defaults=defaults)
    cache = FeeConfigCache(repository, monotonic=clock)
    service = ConfiguredFeeService(repository, cache, clock=lambda: now, ledger=ledger)
    return service, repository, clock


def _payable(service_id: str, biller_code: str = "ELECTROCO") -> PayableService:
    return PayableService(
        service_id=service_id,
        biller_code=biller_code,
        customer_identifier="meter-123",
    )


def _quote(
    service: ConfiguredFeeService,
    session,
    *,
    service_id: str = "electricity",
    biller_code: str = "ELECTROCO",
    payer: Principal = CUSTOMER,
    amount: str = "350.00",
) -> PaymentFee:
    return service.quote(
        session,
        _payable(service_id, biller_code),
        Decimal(amount),
        payer,
    )


class TestQuoting:
    def test_quote_uses_database_rules(self, db_session):
        service, repository, _ = _configured(defaults=_rules())
        repository.save(
            db_session,
            _rules(fixed="3.25"),
            actor=ADMIN,
            reason="new tariff",
            action="FEE_RULE_CHANGED",
        )

        assert _quote(service, db_session).fee == Decimal("3.25")

    def test_empty_database_uses_yaml_defaults(self, db_session):
        service, _, _ = _configured()

        quote = _quote(service, db_session, payer=AGENT)

        assert quote == PaymentFee(Decimal("2.50"), Decimal("1.00"))

    def test_local_update_applies_to_the_next_quote(self, db_session):
        service, _, _ = _configured(defaults=_rules())
        assert _quote(service, db_session).fee == Decimal("2.50")

        service.update_fee_rule(
            db_session,
            "electricity",
            FixedRule(type="fixed", amount=Decimal("3.00")),
            actor=ADMIN,
            reason=REASON,
        )

        assert _quote(service, db_session).fee == Decimal("3.00")

    def test_external_update_waits_for_the_sixty_second_ttl(self, db_session):
        service, repository, clock = _configured(defaults=_rules())
        assert _quote(service, db_session).fee == Decimal("2.50")

        repository.save(
            db_session,
            _rules(fixed="3.00"),
            actor=ADMIN,
            reason="another process",
            action="CONFIG_REPLACED",
        )

        clock.advance(59.9)
        assert _quote(service, db_session).fee == Decimal("2.50")

        clock.advance(0.1)
        assert _quote(service, db_session).fee == Decimal("3.00")


class TestUpdates:
    def test_updating_one_rule_leaves_the_other_rules_unchanged(self, db_session):
        service, repository, _ = _configured(defaults=_rules())
        repository.save(
            db_session,
            _rules(),
            actor=ADMIN,
            reason="seed",
            action="CONFIG_REPLACED",
        )

        updated = service.update_fee_rule(
            db_session,
            "electricity",
            FixedRule(type="fixed", amount=Decimal("6.00")),
            actor=ADMIN,
            reason=REASON,
        )

        assert updated.fees["electricity"].amount == Decimal("6.00")
        assert updated.fees["mobile_topup"].rate == Decimal("0.015")
        assert repository.load(db_session).fees["mobile_topup"].rate == Decimal("0.015")

    def test_a_biller_keyed_rule_can_be_added(self, db_session):
        service, _, _ = _configured(defaults=_rules())

        service.update_fee_rule(
            db_session,
            "ELECTROCO",
            FixedRule(type="fixed", amount=Decimal("9.99")),
            actor=ADMIN,
            reason=REASON,
        )

        quote = _quote(service, db_session, service_id="unknown_service", biller_code="electroco")
        assert quote.fee == Decimal("9.99")

    def test_promotion_can_be_set_and_cleared(self, db_session):
        service, _, _ = _configured(defaults=_rules())
        promotion = PromotionRule(
            biller="ELECTROCO",
            start_date=date(2026, 12, 13),
            end_date=date(2026, 12, 15),
        )

        updated = service.update_promotion(
            db_session,
            promotion,
            actor=ADMIN,
            reason=REASON,
        )
        assert updated.promotion_window() is not None

        cleared = service.update_promotion(
            db_session,
            None,
            actor=ADMIN,
            reason="promotion ended",
        )
        assert cleared.promotion_window() is None

    def test_commission_update_changes_the_agent_share(self, db_session):
        service, _, _ = _configured(defaults=_rules())

        updated = service.update_commission(
            db_session,
            Decimal("0.50"),
            actor=ADMIN,
            reason=REASON,
        )

        assert updated.commission.agent_share_of_fee == Decimal("0.50")
        assert _quote(service, db_session, payer=AGENT) == PaymentFee(
            Decimal("2.50"), Decimal("1.25")
        )

    def test_active_promotion_zeroes_fee_and_commission(self, db_session):
        service, _, _ = _configured(defaults=_rules())
        assert _quote(service, db_session, payer=AGENT) == PaymentFee(
            Decimal("2.50"), Decimal("1.00")
        )

        service.update_promotion(
            db_session,
            PromotionRule(
                biller="ELECTROCO",
                start_date=date(2026, 12, 13),
                end_date=date(2026, 12, 15),
            ),
            actor=ADMIN,
            reason=REASON,
        )

        assert _quote(service, db_session, payer=AGENT) == PaymentFee(
            Decimal("0.00"), Decimal("0.00")
        )

    def test_invalid_commission_is_rejected_before_persistence(self, db_session):
        service, _, _ = _configured(defaults=_rules())

        with pytest.raises(ValueError):
            service.update_commission(
                db_session,
                Decimal("1.50"),
                actor=ADMIN,
                reason=REASON,
            )

        assert db_session.get(FeeConfig, 1) is None
        assert _quote(service, db_session, payer=AGENT) == PaymentFee(
            Decimal("2.50"), Decimal("1.00")
        )

    def test_partial_promotion_is_rejected_before_persistence(self, db_session):
        service, _, _ = _configured(defaults=_rules())

        with pytest.raises(ValueError):
            service.update_promotion(
                db_session,
                PromotionRule(biller="ELECTROCO"),
                actor=ADMIN,
                reason=REASON,
            )

        assert db_session.get(FeeConfig, 1) is None

    def test_invalid_fee_rule_is_rejected_before_persistence(self, db_session):
        service, _, _ = _configured(defaults=_rules())

        with pytest.raises(ValueError):
            service.update_fee_rule(
                db_session,
                "electricity",
                FixedRule(type="fixed", amount=Decimal("-1.00")),
                actor=ADMIN,
                reason=REASON,
            )

        assert db_session.get(FeeConfig, 1) is None

    def test_replace_all_replaces_the_entire_document(self, db_session):
        service, repository, _ = _configured(defaults=_rules())
        replacement = _rules(fixed="7.50", commission="0.25")

        saved = service.replace_all(
            db_session,
            replacement,
            actor=ADMIN,
            reason="bulk import",
        )

        assert saved == replacement
        assert repository.load(db_session) == replacement
        audit = db_session.scalars(
            select(FeeConfigAudit).order_by(FeeConfigAudit.version.desc())
        ).first()
        assert audit is not None
        assert audit.action == "CONFIG_REPLACED"
        assert audit.reason == "bulk import"

    def test_each_update_is_audited(self, db_session):
        service, _, _ = _configured(defaults=_rules())

        service.update_fee_rule(
            db_session,
            "electricity",
            FixedRule(type="fixed", amount=Decimal("3.00")),
            actor=ADMIN,
            reason=REASON,
        )

        audit = db_session.scalars(
            select(FeeConfigAudit).order_by(FeeConfigAudit.version.desc())
        ).first()
        assert audit is not None
        assert audit.changed_by == ADMIN
        assert audit.action == "FEE_RULE_CHANGED"
        assert audit.reason == REASON
        assert audit.version == 1
        assert FeesRules.model_validate(audit.payload).fees["electricity"].amount == Decimal("3.00")


class TestSettlementDelegation:
    def test_settle_and_reverse_post_through_the_configured_ledger(self, db_session):
        ledger = _RecordingLedger()
        service, _, _ = _configured(defaults=_rules(), ledger=ledger)
        reference = UUID(int=7)

        service.settle(
            db_session,
            AGENT.account_id,
            reference,
            PaymentFee(Decimal("2.50"), Decimal("1.00")),
        )
        service.reverse(
            db_session,
            AGENT.account_id,
            reference,
            PaymentFee(Decimal("2.50"), Decimal("1.00")),
            UUID(int=8),
        )

        assert ledger.calls == [
            ("fee_income", reference, Decimal("2.50")),
            ("commission", AGENT.account_id, reference, Decimal("1.00")),
            ("commission_reversal", AGENT.account_id, reference, Decimal("1.00")),
            ("fee_income_reversal", reference, Decimal("2.50")),
        ]

    def test_settle_without_a_ledger_is_rejected(self):
        service, _, _ = _configured()

        with pytest.raises(RuntimeError, match="ledger"):
            service.settle(
                object(),
                UUID(int=1),
                UUID(int=2),
                PaymentFee(Decimal("2.50"), Decimal("1.00")),
            )

    def test_reverse_without_a_ledger_is_rejected(self):
        service, _, _ = _configured()

        with pytest.raises(RuntimeError, match="ledger"):
            service.reverse(
                object(),
                UUID(int=1),
                UUID(int=2),
                PaymentFee(Decimal("2.50"), Decimal("1.00")),
                UUID(int=3),
            )


class TestCachePublication:
    def test_rollback_does_not_publish_uncommitted_fees(self, db_session):
        service, _, _ = _configured(defaults=_rules())
        assert _quote(service, db_session).fee == Decimal("2.50")

        service.update_fee_rule(
            db_session,
            "electricity",
            FixedRule(type="fixed", amount=Decimal("3.00")),
            actor=ADMIN,
            reason=REASON,
        )
        assert _quote(service, db_session).fee == Decimal("3.00")

        db_session.rollback()

        assert _quote(service, db_session).fee == Decimal("2.50")
        assert db_session.get(FeeConfig, 1) is None
        assert db_session.scalars(select(FeeConfigAudit)).all() == []

    def test_committed_updates_are_published_after_the_transaction(self, db_session):
        service, _, _ = _configured(defaults=_rules())
        assert _quote(service, db_session).fee == Decimal("2.50")

        service.update_fee_rule(
            db_session,
            "electricity",
            FixedRule(type="fixed", amount=Decimal("3.00")),
            actor=ADMIN,
            reason=REASON,
        )
        service.update_fee_rule(
            db_session,
            "mobile_topup",
            PercentageRule(
                type="percentage",
                rate=Decimal("0.020"),
                minimum=Decimal("1.00"),
            ),
            actor=ADMIN,
            reason=REASON,
        )
        db_session.commit()

        assert _quote(service, db_session).fee == Decimal("3.00")
        row = db_session.get(FeeConfig, 1)
        assert row is not None
        assert row.version == 2


class TestConfigurationValidation:
    def test_unrepresentable_percentage_rate_is_rejected_before_persistence(self, db_session):
        service, _, _ = _configured(defaults=_rules())

        with pytest.raises(ValueError):
            service.update_fee_rule(
                db_session,
                "mobile_topup",
                PercentageRule(
                    type="percentage",
                    rate=Decimal("1E+100"),
                    minimum=Decimal("1.00"),
                ),
                actor=ADMIN,
                reason=REASON,
            )

        assert db_session.get(FeeConfig, 1) is None
        assert db_session.scalars(select(FeeConfigAudit)).all() == []

    def test_representable_percentage_rate_is_accepted(self, db_session):
        service, _, _ = _configured(defaults=_rules())

        updated = service.update_fee_rule(
            db_session,
            "mobile_topup",
            PercentageRule(
                type="percentage",
                rate=Decimal("1.00"),
                minimum=Decimal("1.00"),
            ),
            actor=ADMIN,
            reason=REASON,
        )

        assert updated.fees["mobile_topup"].rate == Decimal("1.00")
        assert db_session.get(FeeConfig, 1) is not None

    def test_zero_valued_up_to_is_rejected_before_persistence(self, db_session):
        service, _, _ = _configured(defaults=_rules())

        with pytest.raises(ValueError):
            service.update_fee_rule(
                db_session,
                "internet",
                TieredRule(
                    type="tiered",
                    tiers=(
                        TierConfig(up_to=Decimal("0.00"), fee=Decimal("1.00")),
                        TierConfig(above=Decimal("0.00"), fee=Decimal("4.00")),
                    ),
                ),
                actor=ADMIN,
                reason=REASON,
            )

        assert db_session.get(FeeConfig, 1) is None
        assert db_session.scalars(select(FeeConfigAudit)).all() == []
