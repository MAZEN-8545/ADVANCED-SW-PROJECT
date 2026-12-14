import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool


@pytest.fixture()
def db_session():
    """Isolated SQLite database for Biller Catalog domain tests.

    The Catalog fixture registers only the Catalog models, so it must not rely on the
    wallet fixture. SQLite is sufficient for schema and constraint checks; PostgreSQL
    behaviour lives in tests/integration.
    """
    from app.biller_catalog import models  # noqa: F401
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
