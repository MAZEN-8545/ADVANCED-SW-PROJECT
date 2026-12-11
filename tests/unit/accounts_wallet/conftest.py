import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool


@pytest.fixture()
def db_session():
    """Isolated SQLite database for wallet domain tests.

    SQLite is sufficient for registration and basic ledger arithmetic. It is not evidence
    for PostgreSQL row-lock behaviour; those tests live in tests/integration and hard_cases.
    """
    from app.accounts_wallet import models  # noqa: F401
    from app.shared.db import Base

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)

    with Session(engine) as session:
        yield session

    Base.metadata.drop_all(engine)
    engine.dispose()
