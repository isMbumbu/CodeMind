"""commit snapshots

Every index becomes an immutable snapshot of one commit; files and chunks belong to a snapshot.
Existing indexes are carried over as one ready snapshot per repository, with an empty index
signature so the next index re-embeds instead of trusting vectors of unknown provenance.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# SQLite reflects unnamed constraints without names; batch mode needs them to drop one.
SQLITE_NAMES = {"uq": "uq_%(table_name)s_%(column_0_name)s"}


def _old_unique_name() -> str:
    if op.get_bind().dialect.name == "sqlite":
        return "uq_source_files_repository_id"
    return "source_files_repository_id_path_key"  # PostgreSQL's default name


def upgrade() -> None:
    op.create_table(
        "snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("commit_sha", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("index_signature", sa.String(length=64), nullable=False),
        sa.Column("file_count", sa.Integer(), nullable=False),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_snapshots_repository_id"), "snapshots", ["repository_id"], unique=False)

    with op.batch_alter_table("repositories") as batch:
        batch.add_column(sa.Column("active_snapshot_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            "fk_repositories_active_snapshot",
            "snapshots",
            ["active_snapshot_id"],
            ["id"],
            ondelete="SET NULL",
        )
    with op.batch_alter_table("index_jobs") as batch:
        batch.add_column(sa.Column("snapshot_id", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("files_reused", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("chunks_reused", sa.Integer(), nullable=False, server_default="0"))
        batch.create_foreign_key(
            "fk_index_jobs_snapshot_id", "snapshots", ["snapshot_id"], ["id"], ondelete="SET NULL"
        )
    op.add_column("source_files", sa.Column("snapshot_id", sa.Uuid(), nullable=True))
    op.add_column("chunks", sa.Column("snapshot_id", sa.Uuid(), nullable=True))

    # Carry each existing index over as the repository's active snapshot.
    bind = op.get_bind()
    repositories = sa.table(
        "repositories",
        sa.column("id", sa.Uuid()),
        sa.column("commit_sha", sa.String()),
        sa.column("file_count", sa.Integer()),
        sa.column("chunk_count", sa.Integer()),
        sa.column("indexed_at", sa.DateTime(timezone=True)),
        sa.column("active_snapshot_id", sa.Uuid()),
    )
    snapshots = sa.table(
        "snapshots",
        sa.column("id", sa.Uuid()),
        sa.column("repository_id", sa.Uuid()),
        sa.column("commit_sha", sa.String()),
        sa.column("status", sa.String()),
        sa.column("index_signature", sa.String()),
        sa.column("file_count", sa.Integer()),
        sa.column("chunk_count", sa.Integer()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("indexed_at", sa.DateTime(timezone=True)),
    )
    source_files = sa.table(
        "source_files", sa.column("repository_id", sa.Uuid()), sa.column("snapshot_id", sa.Uuid())
    )
    chunks = sa.table("chunks", sa.column("repository_id", sa.Uuid()), sa.column("snapshot_id", sa.Uuid()))

    indexed = bind.execute(
        sa.select(
            repositories.c.id,
            repositories.c.commit_sha,
            repositories.c.file_count,
            repositories.c.chunk_count,
            repositories.c.indexed_at,
        ).where(repositories.c.commit_sha.is_not(None))
    ).all()
    for repo_id, commit_sha, file_count, chunk_count, indexed_at in indexed:
        has_files = bind.execute(
            sa.select(sa.func.count())
            .select_from(source_files)
            .where(source_files.c.repository_id == repo_id)
        ).scalar_one()
        if not has_files:  # the last index failed after clearing the old one: nothing to carry over
            continue
        snapshot_id = uuid.uuid4()
        bind.execute(
            snapshots.insert().values(
                id=snapshot_id,
                repository_id=repo_id,
                commit_sha=commit_sha,
                status="ready",
                index_signature="",
                file_count=file_count,
                chunk_count=chunk_count,
                created_at=indexed_at or datetime.now(UTC),
                indexed_at=indexed_at,
            )
        )
        for table in (source_files, chunks):
            bind.execute(
                table.update().where(table.c.repository_id == repo_id).values(snapshot_id=snapshot_id)
            )
        bind.execute(
            repositories.update().where(repositories.c.id == repo_id).values(active_snapshot_id=snapshot_id)
        )
    # Anything still unassigned belongs to no complete index.
    bind.execute(chunks.delete().where(chunks.c.snapshot_id.is_(None)))
    bind.execute(source_files.delete().where(source_files.c.snapshot_id.is_(None)))

    with op.batch_alter_table("source_files", naming_convention=SQLITE_NAMES) as batch:
        batch.alter_column("snapshot_id", existing_type=sa.Uuid(), nullable=False)
        batch.drop_constraint(_old_unique_name(), type_="unique")
        batch.create_unique_constraint("uq_source_files_snapshot_path", ["snapshot_id", "path"])
        batch.create_foreign_key(
            "fk_source_files_snapshot_id", "snapshots", ["snapshot_id"], ["id"], ondelete="CASCADE"
        )
        batch.create_index("ix_source_files_snapshot_id", ["snapshot_id"], unique=False)
    with op.batch_alter_table("chunks") as batch:
        batch.alter_column("snapshot_id", existing_type=sa.Uuid(), nullable=False)
        batch.create_foreign_key(
            "fk_chunks_snapshot_id", "snapshots", ["snapshot_id"], ["id"], ondelete="CASCADE"
        )
        batch.create_index("ix_chunks_snapshot_id", ["snapshot_id"], unique=False)


def downgrade() -> None:
    # Only the active snapshot fits the old one-index-per-repository schema.
    for table in ("chunks", "source_files"):  # fixed names, not input
        op.execute(
            f"DELETE FROM {table} WHERE snapshot_id NOT IN "
            "(SELECT active_snapshot_id FROM repositories WHERE active_snapshot_id IS NOT NULL)"
        )

    with op.batch_alter_table("chunks") as batch:
        batch.drop_index("ix_chunks_snapshot_id")
        batch.drop_constraint("fk_chunks_snapshot_id", type_="foreignkey")
        batch.drop_column("snapshot_id")
    with op.batch_alter_table("source_files") as batch:
        batch.drop_index("ix_source_files_snapshot_id")
        batch.drop_constraint("fk_source_files_snapshot_id", type_="foreignkey")
        batch.drop_constraint("uq_source_files_snapshot_path", type_="unique")
        batch.create_unique_constraint(_old_unique_name(), ["repository_id", "path"])
        batch.drop_column("snapshot_id")
    with op.batch_alter_table("index_jobs") as batch:
        batch.drop_constraint("fk_index_jobs_snapshot_id", type_="foreignkey")
        batch.drop_column("chunks_reused")
        batch.drop_column("files_reused")
        batch.drop_column("snapshot_id")
    with op.batch_alter_table("repositories") as batch:
        batch.drop_constraint("fk_repositories_active_snapshot", type_="foreignkey")
        batch.drop_column("active_snapshot_id")
    op.drop_index(op.f("ix_snapshots_repository_id"), table_name="snapshots")
    op.drop_table("snapshots")
