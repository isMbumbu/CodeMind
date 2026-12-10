"""GitHub App: registered app, installations, who can use them; private repositories

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "github_apps",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("slug", sa.String(100), nullable=False),
        sa.Column("owner_login", sa.String(100), nullable=False),
        sa.Column("html_url", sa.Text(), nullable=False),
        sa.Column("client_id", sa.String(100), nullable=False),
        sa.Column("client_secret_enc", sa.Text(), nullable=False),
        sa.Column("private_key_enc", sa.Text(), nullable=False),
        sa.Column("webhook_secret_enc", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "github_installations",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("account_login", sa.String(100), nullable=False),
        sa.Column("account_type", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "github_installation_users",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column(
            "installation_id",
            sa.BigInteger(),
            sa.ForeignKey("github_installations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
    )
    with op.batch_alter_table("repositories") as batch:
        batch.add_column(sa.Column("private", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("installation_id", sa.BigInteger(), nullable=True))
        batch.create_foreign_key(
            "fk_repositories_installation",
            "github_installations",
            ["installation_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("ix_repositories_installation_id", ["installation_id"])


def downgrade() -> None:
    with op.batch_alter_table("repositories") as batch:
        batch.drop_index("ix_repositories_installation_id")
        batch.drop_constraint("fk_repositories_installation", type_="foreignkey")
        batch.drop_column("installation_id")
        batch.drop_column("private")
    op.drop_table("github_installation_users")
    op.drop_table("github_installations")
    op.drop_table("github_apps")
