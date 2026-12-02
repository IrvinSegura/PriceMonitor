"""Several users: accounts, per-user subscriptions, dashboard sign-in tokens and invites.

A product's target, pause and "target alert sent" move from `products` to `subscriptions`, so
everyone tracking the same URL shares one download and one price history but keeps their own
target. Existing products and alerts are given to an owner account, which the app links to
PM_TELEGRAM_CHAT_ID the next time it starts.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("telegram_chat_id", sa.String(32), nullable=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("is_admin", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("is_blocked", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("telegram_chat_id", name=op.f("uq_users_telegram_chat_id")),
    )
    op.create_table(
        "subscriptions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("target_price_cents", sa.BigInteger(), nullable=True),
        sa.Column("target_notified", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_subscriptions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_subscriptions_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_subscriptions")),
        sa.UniqueConstraint("user_id", "product_id", name=op.f("uq_subscriptions_user_id")),
    )
    op.create_index("ix_subscriptions_product_id", "subscriptions", ["product_id"])
    op.create_table(
        "auth_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_auth_tokens_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_tokens")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_auth_tokens_token_hash")),
    )
    op.create_index("ix_auth_tokens_user_id", "auth_tokens", ["user_id"])
    op.create_table(
        "invites",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_by_id", sa.Integer(), nullable=True),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_invites_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["used_by_id"],
            ["users.id"],
            name=op.f("fk_invites_used_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invites")),
        sa.UniqueConstraint("code_hash", name=op.f("uq_invites_code_hash")),
    )

    with op.batch_alter_table("alerts") as batch:
        batch.add_column(sa.Column("user_id", sa.Integer(), nullable=True))

    connection = op.get_bind()
    has_data = connection.execute(sa.text("SELECT COUNT(*) FROM products")).scalar()
    if has_data:
        # Everything tracked so far belonged to the single user of earlier versions.
        connection.execute(
            sa.text(
                "INSERT INTO users (name, is_admin, is_blocked, created_at) "
                "VALUES ('Owner', :yes, :no, CURRENT_TIMESTAMP)"
            ).bindparams(
                sa.bindparam("yes", True, type_=sa.Boolean()),
                sa.bindparam("no", False, type_=sa.Boolean()),
            )
        )
        owner_id = connection.execute(sa.text("SELECT MIN(id) FROM users")).scalar()
        connection.execute(
            sa.text(
                """
                INSERT INTO subscriptions
                    (user_id, product_id, target_price_cents, target_notified, is_active,
                     created_at)
                SELECT :owner, id, target_price_cents, target_notified, is_active, created_at
                FROM products
                """
            ).bindparams(owner=owner_id)
        )
        connection.execute(sa.text("UPDATE alerts SET user_id = :owner").bindparams(owner=owner_id))

    with op.batch_alter_table("alerts") as batch:
        batch.alter_column("user_id", existing_type=sa.Integer(), nullable=False)
        batch.create_foreign_key(
            op.f("fk_alerts_user_id_users"), "users", ["user_id"], ["id"], ondelete="CASCADE"
        )
        batch.create_index("ix_alerts_user_id", ["user_id"])
    with op.batch_alter_table("products") as batch:
        batch.drop_column("target_price_cents")
        batch.drop_column("target_notified")
        batch.drop_column("is_active")


def downgrade() -> None:
    # Back to one user: the owner's (lowest user id) subscription of each product wins.
    with op.batch_alter_table("products") as batch:
        batch.add_column(sa.Column("target_price_cents", sa.BigInteger(), nullable=True))
        batch.add_column(
            sa.Column("target_notified", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
        batch.add_column(
            sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False)
        )
    op.execute(
        sa.text(
            """
            UPDATE products SET
                target_price_cents = (
                    SELECT s.target_price_cents FROM subscriptions s
                    WHERE s.product_id = products.id ORDER BY s.user_id LIMIT 1
                ),
                target_notified = COALESCE((
                    SELECT s.target_notified FROM subscriptions s
                    WHERE s.product_id = products.id ORDER BY s.user_id LIMIT 1
                ), :no),
                is_active = COALESCE((
                    SELECT s.is_active FROM subscriptions s
                    WHERE s.product_id = products.id ORDER BY s.user_id LIMIT 1
                ), :yes)
            """
        ).bindparams(
            sa.bindparam("yes", True, type_=sa.Boolean()),
            sa.bindparam("no", False, type_=sa.Boolean()),
        )
    )
    with op.batch_alter_table("alerts") as batch:
        batch.drop_index("ix_alerts_user_id")
        batch.drop_constraint(op.f("fk_alerts_user_id_users"), type_="foreignkey")
        batch.drop_column("user_id")
    op.drop_table("invites")
    op.drop_index("ix_auth_tokens_user_id", table_name="auth_tokens")
    op.drop_table("auth_tokens")
    op.drop_index("ix_subscriptions_product_id", table_name="subscriptions")
    op.drop_table("subscriptions")
    op.drop_table("users")
