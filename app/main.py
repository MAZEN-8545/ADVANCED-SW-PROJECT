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
from app.biller_catalog.api import catalog_error_handler
from app.biller_catalog.api import router as catalog_router
from app.biller_catalog.errors import CatalogError
from app.notifications.composition import NotificationRuntime, build_notification_runtime
from app.notifications.worker import NotificationWorker
from app.payment_processing import PaymentError, PaymentRules, PaymentService
from app.payment_processing.api import payment_error_handler
from app.payment_processing.api import router as payment_router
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
from app.shared.config import get_settings
from app.shared.db import get_session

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
) -> FastAPI:
    resolved_notification_worker = notification_worker
    if resolved_notification_worker is None and notification_runtime is not None:
        resolved_notification_worker = notification_runtime.worker

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        tasks = []
        if payment_service is not None:
            tasks.append(asyncio.create_task(PaymentWorker(payment_service).run()))
        if resolved_notification_worker is not None:
            tasks.append(asyncio.create_task(resolved_notification_worker.run()))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with suppress(asyncio.CancelledError):
                    await task

    application = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)
    resolved_auth = auth
    if resolved_auth is None and payment_service is not None:
        ports = getattr(payment_service, "ports", None)
        if ports is not None:
            resolved_auth = getattr(ports, "auth", None)
    if resolved_auth is None:
        resolved_auth = build_auth(get_settings())
    application.state.payment_service = payment_service
    application.state.auth = resolved_auth
    application.state.reconciliation_service = reconciliation_service
    application.get("/health", tags=["system"])(health)
    application.add_exception_handler(PaymentError, payment_error_handler)
    application.add_exception_handler(WalletError, wallet_error_handler)
    application.add_exception_handler(CatalogError, catalog_error_handler)
    application.add_exception_handler(ReconciliationError, reconciliation_error_handler)

    application.include_router(payment_router)
    application.include_router(accounts_router)
    application.include_router(catalog_router)
    application.include_router(reconciliation_router)
    return application


app = create_app()
