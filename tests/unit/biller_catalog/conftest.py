import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool


class FakeAuth:
    """Injected authentication seam; mirrors the Accounts & Wallet test pattern."""

    def __init__(self) -> None:
        self.principals: dict[str, object] = {}

    def authenticate(self, token: str):
        return self.principals.get(token)


@pytest.fixture()
def api_env():
    """Catalog API app backed by one isolated SQLite database and a fake auth port."""
    from app.biller_catalog import models as catalog_models  # noqa: F401
    from app.main import create_app
    from app.shared import audit as audit_models  # noqa: F401
    from app.shared.db import Base, get_session

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    # Same SQLite recipe as db_session: pysqlite does not begin a transaction
    # before a SAVEPOINT, so RELEASE alone would commit and a failed request
    # could not be rolled back by the caller-owned transaction.
    @event.listens_for(engine, "connect")
    def _disable_pysqlite_implicit_transactions(dbapi_connection, _record):
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _begin_explicitly(connection):
        connection.exec_driver_sql("BEGIN")

    testing_session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(engine)

    auth = FakeAuth()

    def override():
        with testing_session() as session:
            yield session

    application = create_app(auth=auth)
    application.dependency_overrides[get_session] = override

    with TestClient(application, raise_server_exceptions=False) as client:
        yield client, testing_session, auth

    application.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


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
