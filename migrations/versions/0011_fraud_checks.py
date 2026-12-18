"""fraud checks

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-18 00:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fraud_attempts",
        sa.Column("reference", sa.Uuid(), nullable=False),
        sa.Column("payer_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rejection_reason", sa.String(length=200), nullable=True),
        sa.PrimaryKeyConstraint("reference"),
    )
    op.create_index(
        "ix_fraud_attempts_payer_attempted",
        "fraud_attempts",
        ["payer_id", "attempted_at"],
        unique=False,
    )
    op.create_table(
        "fraud_config",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_fraud_config_singleton"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("fraud_config")
    op.drop_index("ix_fraud_attempts_payer_attempted", table_name="fraud_attempts")
    op.drop_table("fraud_attempts")
