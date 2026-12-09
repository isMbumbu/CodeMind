from pathlib import Path

import pytest

from app.ingestion.files import IngestionLimitExceeded, collect_source_files
from app.ingestion.languages import detect_language
from tests.fixture_repo import SKIPPED


def test_collects_only_indexable_source(fixture_repo: Path) -> None:
    result = collect_source_files(fixture_repo, max_file_bytes=500_000, max_files=100)
    paths = {d.path for d in result.documents}
    assert paths == {
        "src/app/auth.py",
        "src/app/db.py",
        "src/web/routes.ts",
        "src/web/billing.ts",
        "README.md",
    }
    for skipped in SKIPPED:
        assert skipped not in paths


def test_symlink_pointing_outside_repo_is_never_read(fixture_repo: Path) -> None:
    result = collect_source_files(fixture_repo, max_file_bytes=500_000, max_files=100)
    assert result.skipped["symlink"] == 1
    assert all("sk-should-never-be-indexed" not in d.content for d in result.documents)


def test_records_skip_reasons(fixture_repo: Path) -> None:
    skipped = collect_source_files(fixture_repo, max_file_bytes=500_000, max_files=100).skipped
    assert skipped["binary"] == 1
    assert skipped["minified"] == 1


def test_language_and_metadata(fixture_repo: Path) -> None:
    docs = {
        d.path: d for d in collect_source_files(fixture_repo, max_file_bytes=500_000, max_files=100).documents
    }
    auth = docs["src/app/auth.py"]
    assert auth.language == "python"
    assert docs["src/web/routes.ts"].language == "typescript"
    assert auth.line_count == len(auth.content.splitlines())
    assert len(auth.sha256) == 64


def test_large_files_are_skipped(fixture_repo: Path) -> None:
    result = collect_source_files(fixture_repo, max_file_bytes=1_000, max_files=100)
    assert "src/web/billing.ts" not in {d.path for d in result.documents}
    assert result.skipped["too_large"] >= 1


def test_file_limit_fails_loudly(fixture_repo: Path) -> None:
    with pytest.raises(IngestionLimitExceeded):
        collect_source_files(fixture_repo, max_file_bytes=500_000, max_files=2)


@pytest.mark.parametrize(
    ("path", "language"),
    [
        ("Dockerfile", "dockerfile"),
        ("src/main.go", "go"),
        ("lib/build/output.py", None),  # inside a skipped directory
        ("src/build.py", "python"),  # a file named like a skipped directory is fine
        ("yarn.lock", None),
        ("static/app.min.js", None),
        ("image.svg", None),
    ],
)
def test_detect_language(path: str, language: str | None) -> None:
    assert detect_language(path) == language
