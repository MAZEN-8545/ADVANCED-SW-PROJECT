"""The production factory wires every payment port and worker dependency."""

from __future__ import annotations

from fastapi.routing import APIRoute

from app import main as app_main
from app.accounts_wallet.adapter import WalletAdapter
from app.biller_catalog.adapter import CatalogAdapter
from app.biller_integration.gateway import BillerGateway
from app.fees_commissions.service import ConfiguredFeeService
from app.fraud_checks.configured import ConfiguredFraudService
from app.notifications.service import NotificationService
from app.shared.auth import TokenAuth
from app.shared.config import get_settings

SECRET = "unit-test-secret-that-is-at-least-32-characters-long"


def test_create_default_app_builds_complete_payment_graph(monkeypatch):
    monkeypatch.setenv("AUTH_TOKEN_SECRET", SECRET)
    get_settings.cache_clear()
    try:
        application = app_main.create_default_app()

        assert isinstance(application.state.auth, TokenAuth)
        service = application.state.payment_service
        assert service is not None
        ports = service.ports
        assert ports.auth is application.state.auth
        assert isinstance(ports.catalog, CatalogAdapter)
        assert isinstance(ports.wallet, WalletAdapter)
        assert isinstance(ports.fraud, ConfiguredFraudService)
        assert isinstance(ports.fees, ConfiguredFeeService)
        assert application.state.fraud_config_service is ports.fraud
        assert application.state.fee_config_service is ports.fees
        assert isinstance(ports.billers, BillerGateway)
        assert isinstance(ports.notifications, NotificationService)
        assert application.state.reconciliation_service is not None
        paths = {
            route.path for route in application.routes if isinstance(route, APIRoute)
        }
        assert "/auth/token" in paths
        assert "/api/admin/fees" in paths
        assert "/api/admin/limits" in paths
    finally:
        get_settings.cache_clear()
