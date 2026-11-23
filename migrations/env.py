"""Alembic environment: reads the DB URL from app settings and uses Base.metadata."""

from alembic import context
from sqlalchemy import create_engine, pool

from app.shared.config import get_settings
from app.shared.db import Base

# Phase 2: each module imports its models here so autogenerate can see them, e.g.
# from app.accounts_wallet import models  # noqa: F401

config = context.config
target_metadata = Base.metadata
url = get_settings().database_url


def run_migrations_offline() -> None:
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
