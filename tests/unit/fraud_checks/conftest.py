import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool


@pytest.fixture()
def db_session():
    """Isolated SQLite database for fraud domain tests."""
    from app.accounts_wallet import models as wallet_models  # noqa: F401
    from app.fraud_checks import models as fraud_models  # noqa: F401
    from app.payment_processing import models as payment_models  # noqa: F401
    from app.shared import audit as audit_models  # noqa: F401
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
