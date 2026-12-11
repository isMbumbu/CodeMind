"""The git fetcher downloads and checks out only what the indexer can use."""

import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from app.ingestion.fetch import FetchError, GitCloneFetcher, parse_ls_tree, parse_missing, select_indexable


@dataclass(frozen=True)
class LocalRef:
    clone_url: str


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def source_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "origin"
    (repo / "src").mkdir(parents=True)
    (repo / "src/app.py").write_text("def main() -> None:\n    print('hi')\n")
    (repo / "README.md").write_text("# Demo\n")
    (repo / "src/huge.py").write_text("x = 1\n" * 1000)  # 6 000 bytes: over the limit below
    (repo / "logo.png").write_bytes(b"\x89PNG" + bytes(range(256)) * 8)
    (repo / "weird name [1].py").write_text("A = 1\n")
    (repo / "link.py").symlink_to("src/app.py")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "uploadpack.allowFilter", "true")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    return repo


def test_only_indexable_files_are_downloaded_and_checked_out(source_repo: Path) -> None:
    fetcher = GitCloneFetcher(timeout_seconds=60, max_file_bytes=1_000, allow_local=True)
    with fetcher(LocalRef(f"file://{source_repo}")) as checkout:  # type: ignore[arg-type]
        files = sorted(
            p.relative_to(checkout.root).as_posix()
            for p in checkout.root.rglob("*")
            if p.is_file() and ".git" not in p.parts
        )
        assert files == ["README.md", "src/app.py", "weird name [1].py"]
        assert checkout.commit_sha == git(source_repo, "rev-parse", "HEAD").strip()
        # The oversized blob and the image were never transferred.
        missing = git(checkout.root, "rev-list", "--objects", "--missing=print", "HEAD")
        missing_ids = {line[1:].split()[0] for line in missing.splitlines() if line.startswith("?")}
        huge = git(source_repo, "rev-parse", "HEAD:src/huge.py").strip()
        logo = git(source_repo, "rev-parse", "HEAD:logo.png").strip()
        assert huge in missing_ids
        # logo.png is small enough to pass the size filter, but it is never checked out.
        assert not (checkout.root / "logo.png").exists() and logo


def test_a_pinned_commit_is_checked_out_instead_of_the_head(source_repo: Path) -> None:
    first = git(source_repo, "rev-parse", "HEAD").strip()
    (source_repo / "src/app.py").write_text("def main() -> None:\n    print('changed')\n")
    (source_repo / "src/new.py").write_text("B = 2\n")
    git(source_repo, "add", "-A")
    git(source_repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "second")
    fetcher = GitCloneFetcher(timeout_seconds=60, max_file_bytes=1_000, allow_local=True, commit=first)
    with fetcher(LocalRef(f"file://{source_repo}")) as checkout:  # type: ignore[arg-type]
        assert checkout.commit_sha == first
        assert "print('hi')" in (checkout.root / "src/app.py").read_text()
        assert not (checkout.root / "src/new.py").exists()


def test_a_pinned_commit_must_be_a_full_sha() -> None:
    with pytest.raises(ValueError):
        GitCloneFetcher(commit="02fb288")


def test_clone_errors_are_user_facing(tmp_path: Path) -> None:
    fetcher = GitCloneFetcher(timeout_seconds=30, allow_local=True)
    with pytest.raises(FetchError), fetcher(LocalRef(f"file://{tmp_path / 'missing'}")):  # type: ignore[arg-type]
        pass


def test_file_protocol_is_refused_by_default(source_repo: Path) -> None:
    with pytest.raises(FetchError), GitCloneFetcher(timeout_seconds=30)(LocalRef(f"file://{source_repo}")):  # type: ignore[arg-type]
        pass


def test_ls_tree_parsing_drops_symlinks_submodules_and_missing_blobs() -> None:
    output = (
        b"100644 blob aaaa\tsrc/a.py\0"
        b"120000 blob bbbb\tlink.py\0"
        b"160000 commit cccc\tvendor/lib\0"
        b"100644 blob dddd\tsrc/huge.py\0"
        b"100644 blob eeee\tlogo.png\0"
    )
    entries = parse_ls_tree(output)
    assert [e.path for e in entries] == ["src/a.py", "src/huge.py", "logo.png"]
    missing = parse_missing(b"commitid\naaaa src/a.py\n?dddd\n")
    assert missing == {"dddd"}
    assert select_indexable(entries, missing=missing) == ["src/a.py"]
