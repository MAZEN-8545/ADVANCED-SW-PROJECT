"""platform account

Seeds the single PayLink platform account and its EGP wallet. Fee income is posted to
this wallet, and agent commission is debited from it. Fixed ids keep the resolution
deterministic and let the wallet service fail clearly when the seed is missing.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-14 12:00:00.000000
"""

import uuid

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

PLATFORM_ACCOUNT_ID = "00000000-0000-0000-0000-000000000001"
PLATFORM_WALLET_ID = "00000000-0000-0000-0000-000000000002"

_ACCOUNT_ID = uuid.UUID(PLATFORM_ACCOUNT_ID)
_WALLET_ID = uuid.UUID(PLATFORM_WALLET_ID)


def _uuid_param(name: str, value: uuid.UUID) -> sa.BindParameter:
    return sa.bindparam(name, value=value, type_=sa.Uuid())


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            INSERT INTO accounts (id, kind, display_name, status, verification_level)
            VALUES (:id, 'PLATFORM', 'PayLink Platform', 'ACTIVE', 'BASIC')
            ON CONFLICT (id) DO NOTHING
            """
        ).bindparams(_uuid_param("id", _ACCOUNT_ID))
    )
    op.execute(
        sa.text(
            """
            INSERT INTO wallets (id, account_id, currency)
            VALUES (:id, :account_id, 'EGP')
            ON CONFLICT (id) DO NOTHING
            """
        ).bindparams(
            _uuid_param("id", _WALLET_ID),
            _uuid_param("account_id", _ACCOUNT_ID),
        )
    )


def downgrade() -> None:
    # Dropping the seed also drops the platform's own ledger history; customer and agent
    # entries are untouched. This mirrors the feature being rolled back entirely.
    op.execute(
        sa.text("DELETE FROM ledger_entries WHERE wallet_id = :id").bindparams(
            _uuid_param("id", _WALLET_ID)
        )
    )
    op.execute(
        sa.text("DELETE FROM wallets WHERE id = :id").bindparams(_uuid_param("id", _WALLET_ID))
    )
    op.execute(
        sa.text("DELETE FROM accounts WHERE id = :id").bindparams(_uuid_param("id", _ACCOUNT_ID))
    )
