import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@pytest.fixture()
def engine():
    """Isolated SQLite database with Payment, Audit and Reconciliation tables."""
    from app.payment_processing import models as payment_models  # noqa: F401
    from app.reconciliation import models as reconciliation_models  # noqa: F401
    from app.shared import audit as audit_models  # noqa: F401
    from app.shared.db import Base

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture()
def sessions(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture()
def db_session(sessions):
    with sessions() as session:
        yield session
