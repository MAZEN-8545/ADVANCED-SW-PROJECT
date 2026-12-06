"""payment processing

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-06 13:34:37.201991
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "payment_inquiries",
        sa.Column("reference", sa.Uuid(), nullable=False),
        sa.Column("payer_id", sa.Uuid(), nullable=False),
        sa.Column("service_id", sa.String(length=100), nullable=False),
        sa.Column("biller_code", sa.String(length=100), nullable=False),
        sa.Column("customer_identifier", sa.String(length=200), nullable=False),
        sa.Column("fields", sa.JSON(), nullable=False),
        sa.Column("customer_sets_amount", sa.Boolean(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("fee", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("commission", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("reference"),
    )
    op.create_table(
        "payments",
        sa.Column("reference", sa.Uuid(), nullable=False),
        sa.Column("payer_id", sa.Uuid(), nullable=False),
        sa.Column("inquiry_reference", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=100), nullable=False),
        sa.Column("biller_code", sa.String(length=100), nullable=False),
        sa.Column("biller_reference", sa.String(length=200), nullable=True),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("fee", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("commission", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "Initiated",
                "FundsHeld",
                "SentToBiller",
                "Completed",
                "Failed",
                "Unknown",
                "Rejected",
                "Refunded",
                name="payment_status",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("biller_deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("unknown_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retry_minutes", sa.JSON(), nullable=True),
        sa.Column("query_attempts", sa.Integer(), nullable=False),
        sa.Column("next_query_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("query_lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("query_token", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "amount > 0 AND fee >= 0 AND commission BETWEEN 0 AND fee", name="ck_payment_amounts"
        ),
        sa.CheckConstraint("query_attempts >= 0", name="ck_payment_query_attempts"),
        sa.ForeignKeyConstraint(
            ["inquiry_reference"],
            ["payment_inquiries.reference"],
        ),
        sa.PrimaryKeyConstraint("reference"),
        sa.UniqueConstraint(
            "payer_id", "idempotency_key", name="uq_payments_payer_idempotency_key"
        ),
    )
    op.create_index(
        "ix_payments_payer_created", "payments", ["payer_id", "created_at"], unique=False
    )
    op.create_index(
        "ix_payments_status_deadline", "payments", ["status", "biller_deadline"], unique=False
    )
    op.create_index(
        "ix_payments_status_query_due", "payments", ["status", "next_query_at"], unique=False
    )
    op.create_table(
        "payment_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("reference", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("from_status", sa.String(length=20), nullable=True),
        sa.Column("to_status", sa.String(length=20), nullable=True),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["reference"],
            ["payments.reference"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_payment_events_reference"), "payment_events", ["reference"], unique=False
    )
    op.create_table(
        "payment_notification_outbox",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["reference"],
            ["payments.reference"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_payment_notification_outbox_due_at"),
        "payment_notification_outbox",
        ["due_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_payment_notification_outbox_reference"),
        "payment_notification_outbox",
        ["reference"],
        unique=False,
    )
    op.create_table(
        "payment_refund_requests",
        sa.Column("reference", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(length=200), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("refunded_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.ForeignKeyConstraint(
            ["reference"],
            ["payments.reference"],
        ),
        sa.PrimaryKeyConstraint("reference"),
    )


def downgrade() -> None:
    op.drop_table("payment_refund_requests")
    op.drop_index(
        op.f("ix_payment_notification_outbox_reference"), table_name="payment_notification_outbox"
    )
    op.drop_index(
        op.f("ix_payment_notification_outbox_due_at"), table_name="payment_notification_outbox"
    )
    op.drop_table("payment_notification_outbox")
    op.drop_index(op.f("ix_payment_events_reference"), table_name="payment_events")
    op.drop_table("payment_events")
    op.drop_index("ix_payments_status_query_due", table_name="payments")
    op.drop_index("ix_payments_status_deadline", table_name="payments")
    op.drop_index("ix_payments_payer_created", table_name="payments")
    op.drop_table("payments")
    op.drop_table("payment_inquiries")
