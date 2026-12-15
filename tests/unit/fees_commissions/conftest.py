import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool


@pytest.fixture()
def db_session():
    """Isolated SQLite database for fee configuration tests.

    SQLite is enough for repository and cache behaviour. PostgreSQL row locking is a
    deployment concern; the repository uses ``SELECT ... FOR UPDATE`` only on that backend.
    """
    from app.fees_commissions import models  # noqa: F401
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
