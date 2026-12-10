from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine

from app.db.models import Base

BACKEND = Path(__file__).resolve().parents[1]


def test_migrations_match_models(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'migrations.db'}"
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")

    engine = create_engine(url)
    with engine.connect() as connection:
        diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    assert diff == [], f"Models and migrations differ; generate a migration: {diff}"
    command.downgrade(config, "base")


def test_snapshot_migration_carries_existing_indexes_over(tmp_path: Path) -> None:
    import uuid

    from sqlalchemy import text

    url = f"sqlite:///{tmp_path / 'carry.db'}"
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "0001")

    engine = create_engine(url)
    indexed, never = uuid.uuid4().hex, uuid.uuid4().hex
    file_id, orphan_file = uuid.uuid4().hex, uuid.uuid4().hex
    with engine.begin() as conn:
        for repo_id, name, sha in ((indexed, "a/indexed", "abc123"), (never, "a/never", None)):
            conn.execute(
                text(
                    "INSERT INTO repositories (id, full_name, name, source_url, status, commit_sha, "
                    "file_count, chunk_count, created_at, indexed_at) VALUES "
                    "(:id, :n, :n, 'https://github.com/x', 'ready', :sha, 1, 1, '2026-12-09', '2026-12-09')"
                ),
                {"id": repo_id, "n": name, "sha": sha},
            )
        for fid, repo_id in ((file_id, indexed), (orphan_file, never)):
            conn.execute(
                text(
                    "INSERT INTO source_files (id, repository_id, path, language, sha256, size_bytes, "
                    "line_count, content) VALUES (:id, :repo, 'a.py', 'python', 'h', 1, 1, 'x')"
                ),
                {"id": fid, "repo": repo_id},
            )
        conn.execute(
            text(
                "INSERT INTO chunks (id, repository_id, file_id, path, language, start_line, end_line, "
                "kind, token_count, text) "
                "VALUES (:id, :repo, :file, 'a.py', 'python', 1, 1, 'window', 1, 'x')"
            ),
            {"id": uuid.uuid4().hex, "repo": indexed, "file": file_id},
        )

    command.upgrade(config, "head")
    with engine.connect() as conn:
        [(snap_id, commit, status, signature)] = conn.execute(
            text("SELECT id, commit_sha, status, index_signature FROM snapshots")
        ).all()
        assert (commit, status, signature) == ("abc123", "ready", "")  # never reused: unknown provenance
        active = dict(conn.execute(text("SELECT id, active_snapshot_id FROM repositories")).all())
        assert active == {indexed: snap_id, never: None}
        assert conn.execute(text("SELECT snapshot_id FROM chunks")).scalars().all() == [snap_id]
        assert conn.execute(text("SELECT id FROM source_files")).scalars().all() == [
            file_id
        ]  # orphan dropped
        # Carried-over snapshots were embedded before they were activated: semantic search works.
        [embedded_at] = conn.execute(text("SELECT embedded_at FROM snapshots")).scalars().all()
        assert embedded_at is not None
    command.downgrade(config, "0001")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM chunks")).scalar_one() == 1


def test_ownership_downgrade_keeps_demos_and_restores_global_names(tmp_path: Path) -> None:
    import uuid

    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    url = f"sqlite:///{tmp_path / 'owners.db'}"
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    engine = create_engine(url)
    user, demo, owned = (uuid.uuid4().hex for _ in range(3))
    insert = (
        "INSERT INTO repositories (id, owner_id, full_name, name, source_url, status, file_count,"
        " chunk_count, created_at) VALUES"
        " (:id, :owner, 'a/b', 'b', 'https://github.com/a/b', 'ready', 0, 0, '2026-12-10')"
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, github_id, login, created_at, last_login_at)"
                " VALUES (:id, 1, 'ada', '2026-12-10', '2026-12-10')"
            ),
            {"id": user},
        )
        conn.execute(text(insert), {"id": demo, "owner": None})
        conn.execute(text(insert), {"id": owned, "owner": user})  # same name, different owner: allowed

    command.downgrade(config, "0003")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT id FROM repositories")).scalars().all() == [demo]
    with pytest.raises(IntegrityError), engine.begin() as conn:  # names are globally unique again
        conn.execute(text(insert.replace(":owner, ", "").replace("owner_id, ", "")), {"id": uuid.uuid4().hex})
