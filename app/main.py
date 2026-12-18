import asyncio
from contextlib import asynccontextmanager, suppress
from typing import Annotated

from fastapi import Depends, FastAPI, Response, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.accounts_wallet.api import router as accounts_router
from app.accounts_wallet.api import wallet_error_handler
from app.accounts_wallet.errors import WalletError
from app.biller_catalog.api import catalog_error_handler
from app.biller_catalog.api import router as catalog_router
from app.biller_catalog.errors import CatalogError
from app.payment_processing import PaymentError, PaymentService
from app.payment_processing.api import payment_error_handler
from app.payment_processing.api import router as payment_router
from app.payment_processing.composition import build_default_payment_service
from app.payment_processing.contracts import AuthPort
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


def create_app(
    payment_service: PaymentService | None = None,
    auth: AuthPort | None = None,
    reconciliation_service: ReconciliationService | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if payment_service is None:
            yield
            return
        task = asyncio.create_task(PaymentWorker(payment_service).run())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    application = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)
    resolved_auth = auth
    if resolved_auth is None and payment_service is not None:
        resolved_auth = payment_service.ports.auth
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

    application.include_router(auth_router)
    application.include_router(payment_router)
    application.include_router(accounts_router)
    application.include_router(catalog_router)
    application.include_router(reconciliation_router)
    return application


def create_default_app() -> FastAPI:
    """Build the production app with every port wired from environment and config.

    Without ``AUTH_TOKEN_SECRET`` the app still starts in fail-closed mode (protected
    routes return 503), which keeps public routes and tests usable. With a secret
    configured, the full payment service and worker are assembled.
    """
    settings = get_settings()
    auth = build_auth(settings)
    if auth is None:
        return create_app()
    service = build_default_payment_service(SessionLocal, auth=auth)
    reconciliation = ReconciliationService(service)
    return create_app(service, auth=auth, reconciliation_service=reconciliation)


app = create_default_app()
