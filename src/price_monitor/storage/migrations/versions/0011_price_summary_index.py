"""An index that holds everything ProductRepository.summaries reads (lowest, highest and
latest price per product and currency), so the overview and the reports read it instead of
every check of every product.

On PostgreSQL it is built CONCURRENTLY, outside the migration's transaction: the checks
table can be large, and the monitor may still be saving prices while `db upgrade` runs.
That was changed after the first release on purpose: the index is the same, so databases
already at 0011 need nothing.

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

_INDEX = "ix_price_observations_summary"
_TABLE = "price_observations"


def upgrade() -> None:
    if op.get_context().dialect.name != "postgresql":
        op.create_index(_INDEX, _TABLE, ["product_id", "currency", "price_cents", "id"])
        return
    with op.get_context().autocommit_block():
        # A concurrent build that failed leaves an invalid index behind: drop it and retry.
        op.drop_index(_INDEX, table_name=_TABLE, postgresql_concurrently=True, if_exists=True)
        op.create_index(
            _INDEX,
            _TABLE,
            ["product_id", "currency", "price_cents", "id"],
            postgresql_concurrently=True,
        )


def downgrade() -> None:
    if op.get_context().dialect.name != "postgresql":
        op.drop_index(_INDEX, table_name=_TABLE)
        return
    with op.get_context().autocommit_block():
        op.drop_index(_INDEX, table_name=_TABLE, postgresql_concurrently=True)
