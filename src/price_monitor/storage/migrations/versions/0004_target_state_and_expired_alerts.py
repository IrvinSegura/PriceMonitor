"""Remember whether the target alert was sent, and which alerts were given up on.

`products.target_notified` replaces "did the price just cross the target?": a target set at
or above the current price used to never alert, because the price never crossed it.
`alerts.gave_up_at` marks alerts that could not be delivered within the retry window, so they
are reported instead of silently dropped.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "products",
        sa.Column("target_notified", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column("alerts", sa.Column("gave_up_at", sa.DateTime(), nullable=True))
    # Products already at or below their target were alerted under the old rule; mark them
    # so the upgrade does not send that alert a second time.
    op.execute(
        sa.text(
            """
            UPDATE products SET target_notified = :yes
            WHERE target_price_cents IS NOT NULL
              AND target_price_cents >= (
                SELECT po.price_cents FROM price_observations po
                WHERE po.product_id = products.id
                ORDER BY po.observed_at DESC, po.id DESC
                LIMIT 1
              )
            """
        ).bindparams(sa.bindparam("yes", True, type_=sa.Boolean()))
    )


def downgrade() -> None:
    with op.batch_alter_table("alerts") as batch:
        batch.drop_column("gave_up_at")
    with op.batch_alter_table("products") as batch:
        batch.drop_column("target_notified")
