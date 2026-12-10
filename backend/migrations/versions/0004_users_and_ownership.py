"""users, sessions, question usage and repository ownership

Repositories gain an owner. Existing repositories keep no owner, which makes them demos: readable
by everyone, including anonymous visitors. A repository name is now unique per owner instead of
globally (PostgreSQL does not treat NULL owners as equal, so demo names are kept unique by the
API).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# SQLite reflects unnamed constraints without names; batch mode needs them to drop one.
SQLITE_NAMES = {"uq": "uq_%(table_name)s_%(column_0_name)s"}


def _old_unique_name() -> str:
    if op.get_bind().dialect.name == "sqlite":
        return "uq_repositories_full_name"
    return "repositories_full_name_key"  # PostgreSQL's default name


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("github_id", sa.BigInteger(), nullable=False),
        sa.Column("login", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("avatar_url", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("github_id"),
    )
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index(op.f("ix_user_sessions_user_id"), "user_sessions", ["user_id"], unique=False)
    op.create_table(
        "question_usage",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("visitor_id", sa.String(length=64), nullable=True),
        sa.Column("ip_hash", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    for column in ("user_id", "visitor_id", "ip_hash", "created_at"):
        op.create_index(op.f(f"ix_question_usage_{column}"), "question_usage", [column], unique=False)

    with op.batch_alter_table("repositories", naming_convention=SQLITE_NAMES) as batch:
        batch.add_column(sa.Column("owner_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            "fk_repositories_owner_id_users", "users", ["owner_id"], ["id"], ondelete="CASCADE"
        )
        batch.drop_constraint(_old_unique_name(), type_="unique")
        batch.create_unique_constraint("uq_repositories_owner_full_name", ["owner_id", "full_name"])
        batch.create_index(op.f("ix_repositories_owner_id"), ["owner_id"], unique=False)


def downgrade() -> None:
    # Owned repositories cannot be represented without owners and a global unique name: keep
    # only the demos (ownerless), as before users existed.
    op.execute("DELETE FROM repositories WHERE owner_id IS NOT NULL")
    with op.batch_alter_table("repositories", naming_convention=SQLITE_NAMES) as batch:
        batch.drop_index(op.f("ix_repositories_owner_id"))
        batch.drop_constraint("uq_repositories_owner_full_name", type_="unique")
        batch.drop_constraint("fk_repositories_owner_id_users", type_="foreignkey")
        batch.drop_column("owner_id")
        batch.create_unique_constraint(_old_unique_name(), ["full_name"])
    op.drop_table("question_usage")
    op.drop_table("user_sessions")
    op.drop_table("users")
