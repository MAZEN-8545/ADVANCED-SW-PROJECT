"""agents and wallet top-ups

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-12 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

_AGENT_SHOP_CHECK = (
    "kind <> 'AGENT' OR ("
    "terminal_code IS NOT NULL AND shop_name IS NOT NULL AND shop_address IS NOT NULL"
    ")"
)


def upgrade() -> None:
    op.add_column("accounts", sa.Column("terminal_code", sa.String(length=30), nullable=True))
    op.add_column("accounts", sa.Column("shop_name", sa.String(length=100), nullable=True))
    op.add_column("accounts", sa.Column("shop_address", sa.String(length=200), nullable=True))
    op.create_index(
        "uq_accounts_terminal_code",
        "accounts",
        ["terminal_code"],
        unique=True,
    )
    op.create_check_constraint(
        "ck_accounts_agent_shop_details",
        "accounts",
        _AGENT_SHOP_CHECK,
    )
    op.create_table(
        "wallet_top_ups",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("wallet_id", sa.Uuid(), nullable=False),
        sa.Column("initiated_by_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "method",
            sa.Enum(
                "SIMULATED_CARD",
                "AGENT_CASH",
                name="topupmethod",
                native_enum=False,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "COMPLETED",
                "FAILED",
                name="topupstatus",
                native_enum=False,
                length=10,
            ),
            server_default="PENDING",
            nullable=False,
        ),
        sa.Column("reference", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("failure_reason", sa.String(length=200), nullable=True),
        sa.Column("ledger_entry_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("amount > 0", name="ck_wallet_top_ups_positive_amount"),
        sa.ForeignKeyConstraint(["wallet_id"], ["wallets.id"], name="fk_wallet_top_ups_wallet_id"),
        sa.ForeignKeyConstraint(
            ["initiated_by_id"], ["accounts.id"], name="fk_wallet_top_ups_initiated_by_id"
        ),
        sa.ForeignKeyConstraint(
            ["ledger_entry_id"],
            ["ledger_entries.id"],
            name="fk_wallet_top_ups_ledger_entry_id",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "wallet_id",
            "idempotency_key",
            name="uq_wallet_top_ups_wallet_idempotency",
        ),
        sa.UniqueConstraint("reference", name="uq_wallet_top_ups_reference"),
        sa.UniqueConstraint("ledger_entry_id", name="uq_wallet_top_ups_ledger_entry_id"),
    )
    op.create_index(
        "ix_wallet_top_ups_wallet_created",
        "wallet_top_ups",
        ["wallet_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_wallet_top_ups_wallet_created", table_name="wallet_top_ups")
    op.drop_table("wallet_top_ups")
    op.drop_constraint("ck_accounts_agent_shop_details", "accounts", type_="check")
    op.drop_index("uq_accounts_terminal_code", table_name="accounts")
    op.drop_column("accounts", "shop_address")
    op.drop_column("accounts", "shop_name")
    op.drop_column("accounts", "terminal_code")
