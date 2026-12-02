"""Sign-in identities and approval: users can sign in with Google and wait for approval.

Adds the OpenID Connect identity (provider + subject, plus the email shown to admins) and an
"is_pending" flag for sign-ups an admin has not approved yet. Existing users are approved.

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("oidc_provider", sa.String(20), nullable=True))
        batch.add_column(sa.Column("oidc_subject", sa.String(255), nullable=True))
        batch.add_column(sa.Column("email", sa.String(320), nullable=True))
        batch.add_column(
            sa.Column("is_pending", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
        batch.create_unique_constraint(
            op.f("uq_users_oidc_provider"), ["oidc_provider", "oidc_subject"]
        )


def downgrade() -> None:
    # Earlier versions have no approval step: a request nobody approved must not become an
    # account that can use the bot, so it is blocked instead (and kept, with its data).
    op.execute(
        sa.text("UPDATE users SET is_blocked = :yes WHERE is_pending = :yes").bindparams(
            sa.bindparam("yes", True, type_=sa.Boolean())
        )
    )
    # Link codes only exist in this version.
    op.execute(sa.text("DELETE FROM auth_tokens WHERE kind = 'link'"))
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint(op.f("uq_users_oidc_provider"), type_="unique")
        batch.drop_column("is_pending")
        batch.drop_column("email")
        batch.drop_column("oidc_subject")
        batch.drop_column("oidc_provider")
