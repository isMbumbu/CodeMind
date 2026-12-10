"""demos are an explicit flag; a repository without an owner is no longer public

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("repositories") as batch:
        batch.add_column(sa.Column("demo", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.create_check_constraint("ck_repositories_private_never_demo", "NOT (demo AND private)")
    # Keep what is public today public: ownerless public repositories were the demos.
    op.execute("UPDATE repositories SET demo = true WHERE owner_id IS NULL AND NOT private")


def downgrade() -> None:
    with op.batch_alter_table("repositories") as batch:
        batch.drop_constraint("ck_repositories_private_never_demo", type_="check")
        batch.drop_column("demo")
