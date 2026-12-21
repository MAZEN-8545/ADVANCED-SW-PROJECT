import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from typing import Annotated

from fastapi import Depends, FastAPI, Response, status
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.accounts_wallet.adapter import RecipientDirectoryAdapter
from app.accounts_wallet.api import router as accounts_router
from app.accounts_wallet.api import wallet_error_handler
from app.accounts_wallet.errors import WalletError
from app.admin.api import router as admin_router
from app.admin.api import support_router as admin_support_router
from app.biller_catalog.api import catalog_error_handler
from app.biller_catalog.api import router as catalog_router
from app.biller_catalog.errors import CatalogError
from app.broker import BrokerRuntime, BrokerSettings, build_broker_runtime
from app.fees_commissions.api import router as admin_fees_router
from app.fees_commissions.service import ConfiguredFeeService
from app.fraud_checks.api import router as admin_limits_router
from app.fraud_checks.configured import ConfiguredFraudService
from app.notifications.composition import NotificationRuntime, build_notification_runtime
from app.notifications.worker import NotificationWorker
from app.payment_processing import PaymentError, PaymentRules, PaymentService
from app.payment_processing.api import payment_error_handler
from app.payment_processing.api import router as payment_router
from app.payment_processing.composition import build_ports
from app.payment_processing.contracts import (
    AuthPort,
    BillerPort,
    CatalogPort,
    FeesPort,
    FraudPort,
    PaymentPorts,
    WalletPort,
)
from app.payment_processing.retries import PaymentWorker
from app.reconciliation import ReconciliationError, ReconciliationService
from app.reconciliation.api import reconciliation_error_handler
from app.reconciliation.api import router as reconciliation_router
from app.shared.auth import build_auth
from app.shared.auth_api import router as auth_router
from app.shared.config import get_settings
from app.shared.db import SessionLocal, get_session

settings = get_settings()

DbSession = Annotated[Session, Depends(get_session)]


def health(response: Response, session: DbSession) -> dict:
    """Liveness and database check. Used by Docker and CI/CD health checks."""
    try:
        session.execute(text("SELECT 1"))
        db = "up"
    except Exception:
        db = "down"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ok" if db == "up" else "degraded",
        "database": db,
        "version": settings.app_version,
    }


def build_payment_service(
    sessions: sessionmaker[Session],
    *,
    auth: AuthPort,
    catalog: CatalogPort,
    wallet: WalletPort,
    fraud: FraudPort,
    fees: FeesPort,
    billers: BillerPort,
    rules: PaymentRules | None = None,
    clock: Callable[[], datetime] | None = None,
) -> tuple[PaymentService, NotificationRuntime]:
    """Bind Payment Processing to the Notifications runtime at the composition root."""
    notification_runtime = build_notification_runtime(
        sessions,
        RecipientDirectoryAdapter(),
    )
    ports = PaymentPorts(
        auth=auth,
        catalog=catalog,
        wallet=wallet,
        fraud=fraud,
        fees=fees,
        billers=billers,
        notifications=notification_runtime.service,
    )
    resolved_rules = rules if rules is not None else PaymentRules.load()
    service = (
        PaymentService(sessions, ports, resolved_rules, clock)
        if clock is not None
        else PaymentService(sessions, ports, resolved_rules)
    )
    return service, notification_runtime


def create_app(
    payment_service: PaymentService | None = None,
    auth: AuthPort | None = None,
    notification_worker: NotificationWorker | None = None,
    reconciliation_service: ReconciliationService | None = None,
    notification_runtime: NotificationRuntime | None = None,
    fee_config_service: ConfiguredFeeService | None = None,
    fraud_config_service: ConfiguredFraudService | None = None,
    broker_runtime: BrokerRuntime | None = None,
) -> FastAPI:
    resolved_notification_worker = notification_worker
    if resolved_notification_worker is None and notification_runtime is not None:
        resolved_notification_worker = notification_runtime.worker

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        tasks = []
        if broker_runtime is None:
            payment_worker = PaymentWorker(payment_service)
        else:
            payment_worker = PaymentWorker(payment_service, handoff_notifications=False)
        if payment_service is not None:
            tasks.append(asyncio.create_task(payment_worker.run()))
        if resolved_notification_worker is not None:
            tasks.append(asyncio.create_task(resolved_notification_worker.run()))
        if broker_runtime is not None:
            tasks.append(asyncio.create_task(broker_runtime.relay.run()))
            tasks.append(asyncio.create_task(broker_runtime.consumer.run()))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with suppress(asyncio.CancelledError):
                    await task
            if broker_runtime is not None:
                broker_runtime.close()

    application = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)
    resolved_auth = auth
    ports = getattr(payment_service, "ports", None) if payment_service is not None else None
    if resolved_auth is None and ports is not None:
        resolved_auth = getattr(ports, "auth", None)
    if resolved_auth is None:
        resolved_auth = build_auth(get_settings())

    # Reuse the exact configured services bound into PaymentPorts so admin reads and
    # writes share the payment path's caches, repositories and transaction boundary.
    if fee_config_service is None and ports is not None:
        candidate = getattr(ports, "fees", None)
        if hasattr(candidate, "update_fee_rule"):
            fee_config_service = candidate
    if fraud_config_service is None and ports is not None:
        candidate = getattr(ports, "fraud", None)
        if hasattr(candidate, "update_daily_limit"):
            fraud_config_service = candidate

    application.state.payment_service = payment_service
    application.state.auth = resolved_auth
    application.state.reconciliation_service = reconciliation_service
    application.state.fee_config_service = fee_config_service
    application.state.fraud_config_service = fraud_config_service
    application.state.broker_runtime = broker_runtime
    application.get("/health", tags=["system"])(health)
    application.add_exception_handler(PaymentError, payment_error_handler)
    application.add_exception_handler(WalletError, wallet_error_handler)
    application.add_exception_handler(CatalogError, catalog_error_handler)
    application.add_exception_handler(ReconciliationError, reconciliation_error_handler)

    application.include_router(auth_router)
    application.include_router(admin_router)
    application.include_router(admin_support_router)
    application.include_router(payment_router)
    application.include_router(accounts_router)
    application.include_router(catalog_router)
    application.include_router(admin_fees_router)
    application.include_router(admin_limits_router)
    application.include_router(reconciliation_router)
    return application


def create_default_app() -> FastAPI:
    """Build the production app with every port wired from environment and config.

    Without ``AUTH_TOKEN_SECRET`` the app still starts in fail-closed mode (protected
    routes return 503), which keeps public routes and tests usable. With a secret
    configured, the full payment and notification services and workers are assembled.
    """
    settings = get_settings()
    auth = build_auth(settings)
    if auth is None:
        return create_app()
    ports = build_ports(auth=auth)
    service, notification_runtime = build_payment_service(
        SessionLocal,
        auth=ports.auth,
        catalog=ports.catalog,
        wallet=ports.wallet,
        fraud=ports.fraud,
        fees=ports.fees,
        billers=ports.billers,
    )
    reconciliation = ReconciliationService(service)
    broker_settings = BrokerSettings.from_env()
    broker_runtime = (
        build_broker_runtime(SessionLocal, notification_runtime.service, broker_settings)
        if broker_settings.enabled
        else None
    )
    return create_app(
        service,
        auth=auth,
        notification_runtime=notification_runtime,
        reconciliation_service=reconciliation,
        fee_config_service=ports.fees,
        fraud_config_service=ports.fraud,
        broker_runtime=broker_runtime,
    )


app = create_default_app()
