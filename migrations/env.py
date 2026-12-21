"""Alembic environment: reads the DB URL from app settings and uses Base.metadata."""

from alembic import context
from sqlalchemy import create_engine, pool

from app.accounts_wallet import models as wallet_models  # noqa: F401
from app.admin import models as admin_models  # noqa: F401
from app.biller_catalog import models as catalog_models  # noqa: F401
from app.biller_integration import models as biller_models  # noqa: F401
from app.broker import models as broker_models  # noqa: F401
from app.fees_commissions import models as fee_models  # noqa: F401
from app.fraud_checks import models as fraud_models  # noqa: F401
from app.notifications import models as notification_models  # noqa: F401
from app.payment_processing import models as payment_models  # noqa: F401
from app.reconciliation import models as reconciliation_models  # noqa: F401
from app.shared import audit as audit_models  # noqa: F401
from app.shared.config import get_settings
from app.shared.db import Base

# Phase 2: each module imports its models here so autogenerate can see them, e.g.
# from app.accounts_wallet import models as wallet_models  # noqa: F401

config = context.config
target_metadata = Base.metadata
url = get_settings().database_url


def include_object(obj, name, type_, reflected, compare_to):
    # Baseline infrastructure is migration-owned and intentionally absent from ORM metadata.
    return not (type_ == "table" and name == "schema_info" and reflected and compare_to is None)


def run_migrations_offline() -> None:
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata, include_object=include_object
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
