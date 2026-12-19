"""broker

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-19 12:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "payment_notification_outbox",
        sa.Column("publish_token", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "payment_notification_outbox",
        sa.Column("publish_lease_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "payment_notification_outbox",
        sa.Column("publish_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "payment_notification_outbox",
        sa.Column("last_publish_error", sa.String(length=500), nullable=True),
    )
    op.add_column(
        "payment_notification_outbox",
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_payment_notification_outbox_pending_due",
        "payment_notification_outbox",
        ["published_at", "due_at"],
        unique=False,
    )
    op.create_table(
        "broker_processed_messages",
        sa.Column("message_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column(
            "processed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("message_id"),
    )


def downgrade() -> None:
    op.drop_table("broker_processed_messages")
    op.drop_index(
        "ix_payment_notification_outbox_pending_due",
        table_name="payment_notification_outbox",
    )
    op.drop_column("payment_notification_outbox", "published_at")
    op.drop_column("payment_notification_outbox", "last_publish_error")
    op.drop_column("payment_notification_outbox", "publish_attempts")
    op.drop_column("payment_notification_outbox", "publish_lease_until")
    op.drop_column("payment_notification_outbox", "publish_token")
