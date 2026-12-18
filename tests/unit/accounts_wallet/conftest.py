import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool


@pytest.fixture()
def db_session():
    """Isolated SQLite database for wallet domain tests.

    SQLite is sufficient for registration and basic ledger arithmetic. It is not evidence
    for PostgreSQL row-lock behaviour; those tests live in tests/integration and hard_cases.

    pysqlite's legacy mode does not begin a transaction before a SAVEPOINT, so
    ``RELEASE`` would commit the row and a caller rollback could not discard it.
    This is the SQLAlchemy-documented recipe that makes SQLite honour an outer
    transaction, matching PostgreSQL savepoint semantics.
    """
    from app.accounts_wallet import models  # noqa: F401
    from app.shared.db import Base

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _disable_pysqlite_implicit_transactions(dbapi_connection, _record):
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin_explicitly(connection):
        connection.exec_driver_sql("BEGIN")

    Base.metadata.create_all(engine)

    with Session(engine) as session:
        yield session

    Base.metadata.drop_all(engine)
    engine.dispose()
