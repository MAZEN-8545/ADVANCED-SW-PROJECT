"""inquiry customer details

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-20 13:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "payment_inquiries",
        sa.Column("customer_name", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "payment_inquiries",
        sa.Column("currency", sa.String(length=3), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("payment_inquiries", "currency")
    op.drop_column("payment_inquiries", "customer_name")
