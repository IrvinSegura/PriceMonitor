"""Long-term monitoring: lasting new prices, and products that stay broken.

A price far from the usual one is remembered while it is checked again (suspect_*); once it
holds for a day it becomes the product's price and comparisons start from then (baseline_since).
failing_since dates the current streak of failed checks, so a product broken for weeks is paused.

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = ("suspect_price_cents", "suspect_currency", "suspect_since", "baseline_since")


def upgrade() -> None:
    op.add_column("products", sa.Column("suspect_price_cents", sa.BigInteger(), nullable=True))
    op.add_column("products", sa.Column("suspect_currency", sa.String(3), nullable=True))
    op.add_column("products", sa.Column("suspect_since", sa.DateTime(), nullable=True))
    op.add_column("products", sa.Column("baseline_since", sa.DateTime(), nullable=True))
    op.add_column("products", sa.Column("failing_since", sa.DateTime(), nullable=True))
    # A streak already under way started no later than its last failed check.
    op.execute("UPDATE products SET failing_since = last_checked_at WHERE consecutive_failures > 0")


def downgrade() -> None:
    with op.batch_alter_table("products") as batch:
        for column in (*_COLUMNS, "failing_since"):
            batch.drop_column(column)
