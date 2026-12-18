"""reconciliation

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-18 00:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "reconciliation_files",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("biller_code", sa.String(length=100), nullable=False),
        sa.Column("settlement_date", sa.Date(), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.Enum(
                "PROCESSED",
                "FAILED",
                name="settlement_file_status",
                native_enum=False,
                length=20,
            ),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_reconciliation_files_biller_date",
        "reconciliation_files",
        ["biller_code", "settlement_date"],
        unique=False,
    )
    op.create_table(
        "reconciliation_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("biller_reference", sa.String(length=200), nullable=False),
        sa.Column("paylink_reference", sa.String(length=200), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("biller_status", sa.String(length=20), nullable=False),
        sa.Column("paid_at", sa.String(length=100), nullable=True),
        sa.Column("matched_payment_id", sa.Uuid(), nullable=True),
        sa.Column("result", sa.String(length=40), nullable=True),
        sa.CheckConstraint("row_number > 0", name="ck_reconciliation_items_row_number_positive"),
        sa.CheckConstraint("amount > 0", name="ck_reconciliation_items_amount_positive"),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["reconciliation_files.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_reconciliation_items_file_row",
        "reconciliation_items",
        ["file_id", "row_number"],
        unique=False,
    )
    op.create_table(
        "reconciliation_reports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("biller_code", sa.String(length=100), nullable=False),
        sa.Column("settlement_date", sa.Date(), nullable=False),
        sa.Column("source_file_name", sa.String(length=255), nullable=False),
        sa.Column(
            "generated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["file_id"], ["reconciliation_files.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_reconciliation_reports_biller_date",
        "reconciliation_reports",
        ["biller_code", "settlement_date"],
        unique=False,
    )
    op.create_table(
        "reconciliation_differences",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("report_id", sa.Uuid(), nullable=False),
        sa.Column(
            "type",
            sa.Enum(
                "MISSING_IN_PAYLINK",
                "MISSING_IN_SETTLEMENT",
                "STATUS_MISMATCH",
                "AMOUNT_MISMATCH",
                "DUPLICATE_IN_FILE",
                "REFERENCE_MISMATCH",
                name="reconciliation_difference_type",
                native_enum=False,
                length=40,
            ),
            nullable=False,
        ),
        sa.Column("paylink_reference", sa.String(length=200), nullable=False),
        sa.Column("biller_reference", sa.String(length=200), nullable=True),
        sa.Column("our_status", sa.String(length=30), nullable=True),
        sa.Column("biller_status", sa.String(length=30), nullable=True),
        sa.Column("our_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("settlement_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("detail", sa.String(length=500), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "OPEN",
                "REVIEWED",
                name="reconciliation_difference_status",
                native_enum=False,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column("review_note", sa.String(length=1000), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["report_id"],
            ["reconciliation_reports.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_reconciliation_differences_report",
        "reconciliation_differences",
        ["report_id"],
        unique=False,
    )
    op.create_index(
        "ix_reconciliation_differences_reference",
        "reconciliation_differences",
        ["paylink_reference"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_reconciliation_differences_reference", table_name="reconciliation_differences"
    )
    op.drop_index("ix_reconciliation_differences_report", table_name="reconciliation_differences")
    op.drop_table("reconciliation_differences")
    op.drop_index("ix_reconciliation_reports_biller_date", table_name="reconciliation_reports")
    op.drop_table("reconciliation_reports")
    op.drop_index("ix_reconciliation_items_file_row", table_name="reconciliation_items")
    op.drop_table("reconciliation_items")
    op.drop_index("ix_reconciliation_files_biller_date", table_name="reconciliation_files")
    op.drop_table("reconciliation_files")
