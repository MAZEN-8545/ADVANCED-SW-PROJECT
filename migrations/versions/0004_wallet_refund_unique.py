"""accounts wallet refund uniqueness

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-12 08:30:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

_CONDITION = sa.text("type = 'REFUND'")


def upgrade() -> None:
    op.create_index(
        "uq_ledger_entries_refund",
        "ledger_entries",
        ["wallet_id", "reference"],
        unique=True,
        postgresql_where=_CONDITION,
        sqlite_where=_CONDITION,
    )


def downgrade() -> None:
    op.drop_index(
        "uq_ledger_entries_refund",
        table_name="ledger_entries",
        postgresql_where=_CONDITION,
        sqlite_where=_CONDITION,
    )
