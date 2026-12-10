"""snapshot embedded_at

A snapshot can now be served before its vectors are complete (keyword search only). Record
when embedding finished. Every existing ready snapshot was activated only after embedding, so
it is complete: backfill with its indexed_at.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("snapshots") as batch:
        batch.add_column(sa.Column("embedded_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE snapshots SET embedded_at = indexed_at WHERE status = 'ready'")


def downgrade() -> None:
    # Older code assumes every active snapshot is fully embedded; a keyword-only one would
    # silently return no semantic results, so drop it from service. Re-index to restore it.
    op.execute(
        "UPDATE repositories SET active_snapshot_id = NULL, status = 'pending' WHERE active_snapshot_id IN "
        "(SELECT id FROM snapshots WHERE embedded_at IS NULL)"
    )
    op.execute("DELETE FROM snapshots WHERE embedded_at IS NULL")
    with op.batch_alter_table("snapshots") as batch:
        batch.drop_column("embedded_at")
