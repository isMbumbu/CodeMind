"""Relational model. PostgreSQL is the source of truth; Qdrant holds a derived vector index.

Every index of a repository is an immutable *snapshot* of one commit. Files and chunks belong
to a snapshot, never directly to the repository, so a new index is built beside the one being
served and replaces it in a single update of `Repository.active_snapshot_id`.

Source files and chunks are stored here (not only in Qdrant) so that:
- tools can read exact file contents at the indexed commit after the clone is gone,
- citations can be verified against real line ranges,
- the vector index can be rebuilt without re-cloning.
"""

import uuid
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy import false as sa_false
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class RepositoryStatus(StrEnum):
    PENDING = "pending"  # registered, never indexed successfully yet
    INDEXING = "indexing"
    READY = "ready"
    FAILED = "failed"


class JobStatus(StrEnum):
    QUEUED = "queued"
    CLONING = "cloning"
    PARSING = "parsing"
    EMBEDDING = "embedding"
    SUCCEEDED = "succeeded"
    FAILED = "failed"

    @property
    def is_active(self) -> bool:
        return self not in (JobStatus.SUCCEEDED, JobStatus.FAILED)


class SnapshotStatus(StrEnum):
    BUILDING = "building"  # being written by an index job; never served
    READY = "ready"


class User(Base):
    """Someone who signed in with GitHub. Only the public profile is kept; no GitHub token."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    github_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    login: Mapped[str] = mapped_column(String(100))
    name: Mapped[str | None] = mapped_column(String(255))
    avatar_url: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UserSession(Base):
    """A signed-in browser. The cookie holds a random token; only its SHA-256 is stored, so a
    database leak does not hand out live sessions. Deleting the row signs the browser out."""

    __tablename__ = "user_sessions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship()


class QuestionUsage(Base):
    """One answered question, for quotas: per user per day, per anonymous visitor in total, and
    per (hashed) IP address per day as a backstop against clearing cookies."""

    __tablename__ = "question_usage"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    visitor_id: Mapped[str | None] = mapped_column(String(64), index=True)
    ip_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Repository(Base):
    __tablename__ = "repositories"
    # Each user has their own repositories (indexes are not shared between users). Repositories
    # without an owner are demos: readable by everyone, including anonymous visitors.
    __table_args__ = (
        UniqueConstraint("owner_id", "full_name", name="uq_repositories_owner_full_name"),
        CheckConstraint("NOT (demo AND private)", name="ck_repositories_private_never_demo"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # Canonical form, e.g. "psf/requests" (lower-case).
    full_name: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(255))
    source_url: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default=RepositoryStatus.PENDING)
    # The snapshot that answers, files and citations are served from. The four fields below
    # mirror it, so listing repositories needs no join.
    active_snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "snapshots.id", ondelete="SET NULL", use_alter=True, name="fk_repositories_active_snapshot"
        )
    )
    commit_sha: Mapped[str | None] = mapped_column(String(64))
    file_count: Mapped[int] = mapped_column(Integer, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Readable by everyone, signed in or not. Only admins publish a repository as a demo (never a
    # private one); having no owner does not make a repository public.
    demo: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    # Private repositories are read through a GitHub App installation, always have an owner, and
    # their code is never sent to a hosted model (app/core/privacy.py).
    private: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
    installation_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("github_installations.id", ondelete="SET NULL"), index=True
    )

    jobs: Mapped[list["IndexJob"]] = relationship(
        back_populates="repository", cascade="all, delete-orphan", passive_deletes=True
    )
    snapshots: Mapped[list["Snapshot"]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
        passive_deletes=True,
        foreign_keys="Snapshot.repository_id",
    )


class Snapshot(Base):
    """One indexed commit. Immutable once ready."""

    __tablename__ = "snapshots"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    commit_sha: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default=SnapshotStatus.BUILDING)
    # Hash of everything that decides chunk boundaries and vectors (chunker, embedding model,
    # prefixes, collection). Chunks and vectors are reused only between equal signatures.
    # Empty for snapshots migrated from before signatures existed: never reused.
    index_signature: Mapped[str] = mapped_column(String(64), default="")
    file_count: Mapped[int] = mapped_column(Integer, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When every chunk had its vector stored. A first index is served as soon as its files and
    # chunks are saved, before embedding: until this is set it answers with keyword search only.
    embedded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    repository: Mapped[Repository] = relationship(back_populates="snapshots", foreign_keys=[repository_id])

    @property
    def semantic_ready(self) -> bool:
        return self.embedded_at is not None


class IndexJob(Base):
    __tablename__ = "index_jobs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(32), default=JobStatus.QUEUED)
    # The snapshot this job built (or found already up to date).
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("snapshots.id", ondelete="SET NULL"))
    files_indexed: Mapped[int] = mapped_column(Integer, default=0)
    chunks_total: Mapped[int] = mapped_column(Integer, default=0)
    chunks_embedded: Mapped[int] = mapped_column(Integer, default=0)
    # Incremental indexing: files unchanged since the previous snapshot, whose chunks and
    # vectors were copied instead of re-embedded.
    files_reused: Mapped[int] = mapped_column(Integer, default=0)
    chunks_reused: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    repository: Mapped[Repository] = relationship(back_populates="jobs")


class SourceFile(Base):
    __tablename__ = "source_files"
    __table_args__ = (UniqueConstraint("snapshot_id", "path", name="uq_source_files_snapshot_path"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    snapshot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("snapshots.id", ondelete="CASCADE"), index=True)
    path: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(32))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    line_count: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    # Static-analysis facts (definitions, imports, calls, routes...) as JSON, and the analyzer
    # version that produced them: an unchanged file in the next snapshot reuses them.
    facts: Mapped[str | None] = mapped_column(Text)
    facts_version: Mapped[str | None] = mapped_column(String(32))


class SnapshotGraph(Base):
    """The code graph of one snapshot, linked from its files' facts. Rebuilt when the analyzer
    version changes; deleted with the snapshot."""

    __tablename__ = "snapshot_graphs"

    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("snapshots.id", ondelete="CASCADE"), primary_key=True
    )
    analyzer_version: Mapped[str] = mapped_column(String(32))
    data: Mapped[str] = mapped_column(Text)
    file_count: Mapped[int] = mapped_column(Integer, default=0)  # files with facts
    symbol_count: Mapped[int] = mapped_column(Integer, default=0)
    edge_count: Mapped[int] = mapped_column(Integer, default=0)
    build_ms: Mapped[int] = mapped_column(Integer, default=0)
    built_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Chunk(Base):
    __tablename__ = "chunks"

    # Same UUID as the Qdrant point id.
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), index=True
    )
    snapshot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("snapshots.id", ondelete="CASCADE"), index=True)
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("source_files.id", ondelete="CASCADE"), index=True)
    path: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(32))
    start_line: Mapped[int] = mapped_column(Integer)
    end_line: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(32), default="window")
    token_count: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)


class GitHubApp(Base):
    """The GitHub App this deployment registered (created from a manifest). Its secrets are
    encrypted with DATA_ENCRYPTION_KEY; installation tokens are never stored, only minted."""

    __tablename__ = "github_apps"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)  # GitHub's app id
    slug: Mapped[str] = mapped_column(String(100))
    owner_login: Mapped[str] = mapped_column(String(100))
    html_url: Mapped[str] = mapped_column(Text)
    client_id: Mapped[str] = mapped_column(String(100))
    client_secret_enc: Mapped[str] = mapped_column(Text)
    private_key_enc: Mapped[str] = mapped_column(Text)
    webhook_secret_enc: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class GitHubInstallation(Base):
    """An installation of the App on a user account or organization."""

    __tablename__ = "github_installations"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)  # GitHub's id
    account_login: Mapped[str] = mapped_column(String(100))
    account_type: Mapped[str] = mapped_column(String(32))  # User | Organization
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class InstallationAccess(Base):
    """A user GitHub confirmed can access an installation (checked with the user's own token at
    connect time; the token is then discarded)."""

    __tablename__ = "github_installation_users"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    installation_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("github_installations.id", ondelete="CASCADE"), primary_key=True
    )
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
