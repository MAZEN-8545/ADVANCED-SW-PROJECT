import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool


@pytest.fixture()
def db_session():
    """Isolated SQLite database for Biller Catalog domain tests.

    The Catalog fixture registers only the Catalog models, so it must not rely on the
    wallet fixture. SQLite is sufficient for schema and constraint checks; PostgreSQL
    behaviour lives in tests/integration.

    pysqlite's legacy mode does not begin a transaction before a SAVEPOINT, so
    ``RELEASE`` would commit the row and a caller rollback could not discard it.
    This is the SQLAlchemy-documented recipe that makes SQLite honour an outer
    transaction, matching PostgreSQL savepoint semantics.
    """
    from app.biller_catalog import models  # noqa: F401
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
