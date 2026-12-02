"""Store cents as BIGINT.

A 32-bit INTEGER holds at most 21,474,836.47 in cents, which prices in COP, CLP or ARS pass
easily on PostgreSQL. SQLite integers are already 64-bit, so there this only fixes the
declared type (batch mode copies each table).

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CENTS_COLUMNS = (
    ("products", "target_price_cents", True),
    ("price_observations", "price_cents", False),
    ("alerts", "price_cents", False),
)


def upgrade() -> None:
    for table, column, nullable in _CENTS_COLUMNS:
        with op.batch_alter_table(table) as batch:
            batch.alter_column(
                column,
                existing_type=sa.Integer(),
                type_=sa.BigInteger(),
                existing_nullable=nullable,
            )


def downgrade() -> None:
    # Fails on PostgreSQL if any stored amount no longer fits in 32 bits, which is the point.
    for table, column, nullable in _CENTS_COLUMNS:
        with op.batch_alter_table(table) as batch:
            batch.alter_column(
                column,
                existing_type=sa.BigInteger(),
                type_=sa.Integer(),
                existing_nullable=nullable,
            )
