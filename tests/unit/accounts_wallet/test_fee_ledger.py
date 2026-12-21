"""Ledger posting for fee income and agent commission (Slice G).

These are wallet-domain writes: the wallet module owns the platform account and
the double-entry rows. Idempotency relies on the caller's payment-row lock plus
the wallet row lock taken here.
"""

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.accounts_wallet.errors import WalletNotFoundError
from app.accounts_wallet.fee_ledger import FeeLedgerAdapter
from app.accounts_wallet.models import (
    PLATFORM_ACCOUNT_ID,
    LedgerEntry,
    Platform,
    Wallet,
)
from app.accounts_wallet.service import WalletService, register_agent, register_customer

REFERENCE = uuid4()


def _seed(session) -> SimpleNamespace:
    platform = Platform(id=PLATFORM_ACCOUNT_ID, display_name="PayLink Platform")
    session.add(platform)
    session.flush()
    platform_wallet = Wallet(account_id=platform.id, currency="EGP")
    session.add(platform_wallet)
    session.flush()

    customer, customer_wallet = register_customer(
        session,
        phone_number="01000000001",
        display_name="Mona Hassan",
        password="CorrectHorse1!",
    )
    agent, agent_wallet = register_agent(
        session,
        phone_number="01000000002",
        display_name="Shop Agent",
        terminal_code="T-001",
        shop_name="Shop",
        shop_address="Street",
        password="CorrectHorse1!",
    )
    return SimpleNamespace(
        platform_wallet=platform_wallet,
        agent=agent,
        agent_wallet=agent_wallet,
        customer_wallet=customer_wallet,
    )


def _balance(session, wallet) -> Decimal:
    return WalletService(session).balances(wallet.id).available


def _entries(session, wallet) -> list[LedgerEntry]:
    return list(
        session.scalars(
            select(LedgerEntry)
            .where(LedgerEntry.wallet_id == wallet.id)
            .order_by(LedgerEntry.type, LedgerEntry.available_delta)
        )
    )


def _pairs(session, wallet) -> list[tuple[str, Decimal]]:
    return [(entry.type.value, entry.available_delta) for entry in _entries(session, wallet)]


class TestFeeIncome:
    def test_posts_the_charged_fee_to_the_platform_wallet(self, db_session):
        seeded = _seed(db_session)

        WalletService(db_session).post_fee_income(str(REFERENCE), Decimal("2.50"))

        assert _balance(db_session, seeded.platform_wallet) == Decimal("2.50")
        assert _pairs(db_session, seeded.platform_wallet) == [("FEE_INCOME", Decimal("2.50"))]
        entry = _entries(db_session, seeded.platform_wallet)[0]
        assert entry.held_delta == Decimal("0.00")
        assert entry.reference == str(REFERENCE)

    def test_is_idempotent_for_the_same_payment(self, db_session):
        seeded = _seed(db_session)
        service = WalletService(db_session)

        service.post_fee_income(str(REFERENCE), Decimal("2.50"))
        service.post_fee_income(str(REFERENCE), Decimal("2.50"))

        assert _balance(db_session, seeded.platform_wallet) == Decimal("2.50")
        assert len(_entries(db_session, seeded.platform_wallet)) == 1

    def test_reversal_debits_the_platform_wallet(self, db_session):
        seeded = _seed(db_session)
        service = WalletService(db_session)

        service.post_fee_income(str(REFERENCE), Decimal("2.50"))
        service.reverse_fee_income(str(REFERENCE), Decimal("2.50"))

        assert _balance(db_session, seeded.platform_wallet) == Decimal("0.00")

    def test_reversal_is_idempotent(self, db_session):
        seeded = _seed(db_session)
        service = WalletService(db_session)

        service.post_fee_income(str(REFERENCE), Decimal("2.50"))
        service.reverse_fee_income(str(REFERENCE), Decimal("2.50"))
        service.reverse_fee_income(str(REFERENCE), Decimal("2.50"))

        assert _balance(db_session, seeded.platform_wallet) == Decimal("0.00")

    def test_missing_platform_wallet_is_reported(self, db_session):
        register_customer(
            db_session,
            phone_number="01000000001",
            display_name="Mona Hassan",
            password="CorrectHorse1!",
        )

        with pytest.raises(WalletNotFoundError, match="platform"):
            WalletService(db_session).post_fee_income(str(REFERENCE), Decimal("2.50"))


class TestCommission:
    def test_moves_the_commission_from_the_platform_to_the_agent(self, db_session):
        seeded = _seed(db_session)
        service = WalletService(db_session)

        service.post_fee_income(str(REFERENCE), Decimal("2.50"))
        service.pay_commission(seeded.agent.id, str(REFERENCE), Decimal("1.00"))

        assert _balance(db_session, seeded.platform_wallet) == Decimal("1.50")
        assert _balance(db_session, seeded.agent_wallet) == Decimal("1.00")
        assert _pairs(db_session, seeded.platform_wallet) == [
            ("COMMISSION_DEBIT", Decimal("-1.00")),
            ("FEE_INCOME", Decimal("2.50")),
        ]
        assert _pairs(db_session, seeded.agent_wallet) == [("COMMISSION_CREDIT", Decimal("1.00"))]

    def test_is_idempotent_for_the_same_payment(self, db_session):
        seeded = _seed(db_session)
        service = WalletService(db_session)

        service.post_fee_income(str(REFERENCE), Decimal("2.50"))
        service.pay_commission(seeded.agent.id, str(REFERENCE), Decimal("1.00"))
        service.pay_commission(seeded.agent.id, str(REFERENCE), Decimal("1.00"))

        assert _balance(db_session, seeded.platform_wallet) == Decimal("1.50")
        assert _balance(db_session, seeded.agent_wallet) == Decimal("1.00")

    def test_reversal_debits_the_agent_and_credits_the_platform(self, db_session):
        seeded = _seed(db_session)
        service = WalletService(db_session)

        service.post_fee_income(str(REFERENCE), Decimal("2.50"))
        service.pay_commission(seeded.agent.id, str(REFERENCE), Decimal("1.00"))
        service.reverse_commission(seeded.agent.id, str(REFERENCE), Decimal("1.00"))

        assert _balance(db_session, seeded.platform_wallet) == Decimal("2.50")
        assert _balance(db_session, seeded.agent_wallet) == Decimal("0.00")

    def test_reversal_can_make_the_agent_balance_negative(self, db_session):
        seeded = _seed(db_session)
        service = WalletService(db_session)

        # The agent never received the commission, or already spent it.
        service.reverse_commission(seeded.agent.id, str(REFERENCE), Decimal("1.00"))

        assert _balance(db_session, seeded.agent_wallet) == Decimal("-1.00")
        assert _balance(db_session, seeded.platform_wallet) == Decimal("1.00")

    def test_reversal_is_idempotent(self, db_session):
        seeded = _seed(db_session)
        service = WalletService(db_session)

        service.post_fee_income(str(REFERENCE), Decimal("2.50"))
        service.pay_commission(seeded.agent.id, str(REFERENCE), Decimal("1.00"))
        service.reverse_commission(seeded.agent.id, str(REFERENCE), Decimal("1.00"))
        service.reverse_commission(seeded.agent.id, str(REFERENCE), Decimal("1.00"))

        assert _balance(db_session, seeded.agent_wallet) == Decimal("0.00")

    def test_unknown_agent_wallet_is_reported(self, db_session):
        _seed(db_session)

        with pytest.raises(WalletNotFoundError):
            WalletService(db_session).pay_commission(uuid4(), str(REFERENCE), Decimal("1.00"))


def test_settlement_then_reversal_conserves_money(db_session):
    seeded = _seed(db_session)
    service = WalletService(db_session)
    fee = Decimal("2.50")
    commission = Decimal("1.00")

    service.post_fee_income(str(REFERENCE), fee)
    service.pay_commission(seeded.agent.id, str(REFERENCE), commission)
    service.reverse_commission(seeded.agent.id, str(REFERENCE), commission)
    service.reverse_fee_income(str(REFERENCE), fee)

    assert _balance(db_session, seeded.platform_wallet) == Decimal("0.00")
    assert _balance(db_session, seeded.agent_wallet) == Decimal("0.00")
    assert _balance(db_session, seeded.customer_wallet) == Decimal("0.00")


def test_fee_ledger_adapter_forwards_uuid_payment_references(db_session):
    seeded = _seed(db_session)
    adapter = FeeLedgerAdapter()
    fee = Decimal("2.50")
    commission = Decimal("1.00")

    adapter.post_fee_income(db_session, REFERENCE, fee)
    adapter.pay_commission(db_session, seeded.agent.id, REFERENCE, commission)
    adapter.reverse_commission(db_session, seeded.agent.id, REFERENCE, commission)
    adapter.reverse_fee_income(db_session, REFERENCE, fee)

    assert _balance(db_session, seeded.platform_wallet) == Decimal("0.00")
    assert _balance(db_session, seeded.agent_wallet) == Decimal("0.00")
    assert {entry.reference for entry in _entries(db_session, seeded.platform_wallet)} == {
        str(REFERENCE)
    }
