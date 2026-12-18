"""Composition root: assemble all adapters, services, and ports.

Payment Processing binds the concrete implementations at startup; no module
imports another's concrete class. The contract interfaces are defined in
``payment_processing/contracts.py`` and each module provides its own adapter.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from app.accounts_wallet.adapter import WalletAdapter
from app.accounts_wallet.fee_ledger import FeeLedgerAdapter
from app.biller_catalog.adapter import CatalogAdapter
from app.biller_integration.config import load_config
from app.biller_integration.gateway import BillerGateway
from app.fees_commissions.cache import FeeConfigCache
from app.fees_commissions.repository import FeeConfigRepository
from app.fees_commissions.service import ConfiguredFeeService
from app.fraud_checks.cache import FraudConfigCache
from app.fraud_checks.configured import ConfiguredFraudService
from app.fraud_checks.repository import FraudConfigRepository
from app.payment_processing.config import PaymentRules
from app.payment_processing.contracts import (
    AuthPort,
    PaymentNotice,
    PaymentPorts,
)
from app.payment_processing.service import PaymentService
from app.shared.auth import TokenAuth, build_auth
from app.shared.config import get_settings


class NullNotificationAdapter:
    """Interim NotificationPort until the Notifications branch is merged.

    Payment Processing still owns its durable outbox; this adapter only prevents
    the payment path from failing while delivery is not configured.
    """

    def enqueue(self, session: Session, notice: PaymentNotice) -> None:
        return None

    def history(self, session: Session, reference: UUID) -> list[dict[str, Any]]:
        return []


def build_ports(
    auth: AuthPort | None = None,
    biller_config: Mapping[str, Any] | None = None,
    *,
    transport: object | None = None,
) -> PaymentPorts:
    """Compose the full set of PaymentPorts for PaymentService.

    Adding a new biller only needs an adapter file, one ``_REGISTRY`` entry, one
    ``config/billers.yaml`` entry and a fee rule; this function does not change
    (hard case 8).
    """
    if auth is None:
        auth = build_auth(get_settings())
    if auth is None:
        raise ValueError("AUTH_TOKEN_SECRET must be configured to compose the application")

    if biller_config is None:
        biller_config = load_config()

    fraud_repository = FraudConfigRepository()
    fraud_cache = FraudConfigCache(fraud_repository)

    fee_repository = FeeConfigRepository()
    fee_cache = FeeConfigCache(fee_repository)

    return PaymentPorts(
        auth=auth,
        catalog=CatalogAdapter(),
        wallet=WalletAdapter(),
        fraud=ConfiguredFraudService(fraud_repository, fraud_cache),
        fees=ConfiguredFeeService(
            fee_repository,
            fee_cache,
            ledger=FeeLedgerAdapter(),
        ),
        billers=BillerGateway(biller_config, transport=transport),
        notifications=NullNotificationAdapter(),
    )


def build_payment_service(
    sessions: sessionmaker[Session],
    *,
    auth: AuthPort | None = None,
    biller_config: Mapping[str, Any] | None = None,
    rules: PaymentRules | None = None,
    transport: object | None = None,
) -> PaymentService:
    """Create a fully wired PaymentService from the default adapters."""
    return PaymentService(
        sessions,
        build_ports(auth, biller_config, transport=transport),
        rules if rules is not None else PaymentRules.load(),
    )


def build_default_payment_service(
    sessions: sessionmaker[Session],
    *,
    auth: TokenAuth | None = None,
) -> PaymentService:
    """Convenience entry point for the production app and integration tests."""
    return build_payment_service(sessions, auth=auth)
