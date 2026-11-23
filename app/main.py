from typing import Annotated

from fastapi import Depends, FastAPI, Response, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.shared.config import get_settings
from app.shared.db import get_session

settings = get_settings()
app = FastAPI(title=settings.app_name, version=settings.app_version)

DbSession = Annotated[Session, Depends(get_session)]


@app.get("/health", tags=["system"])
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
