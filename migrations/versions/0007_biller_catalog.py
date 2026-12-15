"""biller catalog

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-15 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "billers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "category",
            sa.Enum(
                "ELECTRICITY",
                "WATER",
                "MOBILE",
                "INTERNET",
                name="billercategory",
                native_enum=False,
                length=20,
            ),
            nullable=False,
        ),
        sa.Column(
            "integration_style",
            sa.Enum(
                "REST_SYNC",
                "SOAP_XML",
                "REST_ASYNC_CALLBACK",
                "BATCH_FILE",
                name="integrationstyle",
                native_enum=False,
                length=24,
            ),
            nullable=True,
        ),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code", name="uq_billers_code"),
    )
    op.create_table(
        "biller_services",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("biller_id", sa.Uuid(), nullable=False),
        sa.Column("public_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("identifier_field", sa.String(length=64), nullable=False),
        sa.Column(
            "customer_sets_amount",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("min_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("max_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("min_amount > 0", name="ck_biller_services_min_amount_positive"),
        sa.CheckConstraint(
            "max_amount >= min_amount", name="ck_biller_services_max_amount_not_below_min"
        ),
        sa.ForeignKeyConstraint(["biller_id"], ["billers.id"], name="fk_biller_services_biller_id"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id", name="uq_biller_services_public_id"),
    )
    op.create_index(
        "ix_biller_services_biller_id",
        "biller_services",
        ["biller_id"],
        unique=False,
    )
    op.create_table(
        "service_input_fields",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("service_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("validation_pattern", sa.String(length=255), nullable=True),
        sa.Column("display_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("is_required", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.CheckConstraint(
            "display_order >= 0", name="ck_service_input_fields_display_order_non_negative"
        ),
        sa.ForeignKeyConstraint(
            ["service_id"], ["biller_services.id"], name="fk_service_input_fields_service_id"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("service_id", "name", name="uq_service_input_fields_service_id_name"),
    )


def downgrade() -> None:
    op.drop_table("service_input_fields")
    op.drop_index("ix_biller_services_biller_id", table_name="biller_services")
    op.drop_table("biller_services")
    op.drop_table("billers")
