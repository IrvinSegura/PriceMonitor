"""An index that holds everything ProductRepository.summaries reads (lowest, highest and
latest price per product and currency), so the overview and the reports read it instead of
every check of every product.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-02
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_price_observations_summary",
        "price_observations",
        ["product_id", "currency", "price_cents", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_price_observations_summary", table_name="price_observations")
