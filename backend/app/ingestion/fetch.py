"""Fetching repository sources. The pipeline depends on the `RepositoryFetcher` protocol so tests
can supply a local directory instead of cloning from GitHub."""

import base64
import os
import re
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.ingestion.languages import detect_language
from app.ingestion.urls import GitHubRepoRef


class FetchError(Exception):
    """A user-facing failure to obtain the repository sources."""


@dataclass(frozen=True)
class Checkout:
    root: Path
    commit_sha: str


class RepositoryFetcher(Protocol):
    def __call__(self, ref: GitHubRepoRef, token: str | None = None) -> AbstractContextManager[Checkout]: ...


def _token_env(token: str | None) -> dict[str, str]:
    """Credentials for one clone, as git configuration passed through the environment: never on
    the command line (visible to `ps`), in the clone URL or in the clone's .git/config."""
    if not token:
        return {}
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {basic}",
    }


# Hardened git invocation: never prompt for credentials, never follow file:// or
# other local transports, never materialise symlinks, never download LFS blobs.
_GIT_CONFIG = [
    "-c",
    "core.symlinks=false",
    "-c",
    "protocol.file.allow=never",
    "-c",
    "protocol.ext.allow=never",
]
_GIT_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_LFS_SKIP_SMUDGE": "1",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_ASKPASS": "/bin/true",
    # Never download objects the partial clone left out (git >= 2.44; older versions ignore it).
    "GIT_NO_LAZY_FETCH": "1",
}


def _classify_clone_error(stderr: str) -> str:
    lowered = stderr.lower()
    if "not found" in lowered or "could not read username" in lowered or "authentication" in lowered:
        return "Repository not found, or it is not public."
    if "timed out" in lowered or "could not resolve host" in lowered:
        return "Could not reach GitHub. Try again shortly."
    return "Could not clone the repository."


@dataclass(frozen=True)
class TreeEntry:
    path: str
    object_id: str


def parse_ls_tree(output: bytes) -> list[TreeEntry]:
    """Parse `git ls-tree -r -z` into regular files. Symlinks (mode 120000) and submodules
    (commits) are dropped: they are never indexed. (`--long` is not used: asking for sizes
    makes git download the blobs the partial clone left out.)"""
    entries = []
    for record in output.split(b"\0"):
        if not record:
            continue
        meta, _, raw_path = record.partition(b"\t")
        mode, kind, object_id = meta.split()
        if kind != b"blob" or mode == b"120000":
            continue
        entries.append(
            TreeEntry(path=raw_path.decode("utf-8", "surrogateescape"), object_id=object_id.decode())
        )
    return entries


def parse_missing(output: bytes) -> set[str]:
    """Object ids that `git rev-list --objects --missing=print` reports as absent (`?id`)."""
    return {line[1:].split()[0].decode() for line in output.splitlines() if line.startswith(b"?")}


def select_indexable(entries: list[TreeEntry], *, missing: set[str]) -> list[str]:
    """The paths worth checking out: a supported language, and content that was downloaded
    (blobs over the size limit were filtered out by the clone). `collect_source_files`
    applies the full rules (empty, binary, minified...) afterwards."""
    return [e.path for e in entries if e.object_id not in missing and detect_language(e.path) is not None]


class GitCloneFetcher:
    """Shallow, partial clone of the default branch.

    Only file contents up to `max_file_bytes` are downloaded (`--filter=blob:limit`), and
    only files the indexer can use are checked out, so images, videos, fonts, archives and
    other assets are never transferred. On asset-heavy repositories this is most of the
    download.

    `commit` pins the checkout to one full commit SHA instead of the default branch's head
    (evaluation datasets are labelled at a fixed commit). Users always index the head.
    """

    def __init__(
        self,
        timeout_seconds: int = 180,
        *,
        max_file_bytes: int = 500_000,
        allow_local: bool = False,
        commit: str | None = None,
    ) -> None:
        if commit is not None and not re.fullmatch(r"[0-9a-f]{40}", commit):
            raise ValueError("commit must be a full 40-character SHA")
        self.timeout_seconds = timeout_seconds
        self.max_file_bytes = max_file_bytes
        self.commit = commit
        # Tests clone from a local path; production never allows the file protocol.
        self._config = list(_GIT_CONFIG)
        if allow_local:
            self._config[self._config.index("protocol.file.allow=never")] = "protocol.file.allow=always"

    def _git(
        self,
        *args: str,
        cwd: Path | None = None,
        stdin: bytes | None = None,
        env: dict[str, str] | None = None,
    ) -> bytes:
        return subprocess.run(
            ["git", *self._config, *args],
            cwd=cwd,
            input=stdin,
            check=True,
            capture_output=True,
            timeout=self.timeout_seconds,
            env={**os.environ, **_GIT_ENV, **(env or {})},
        ).stdout

    @contextmanager
    def __call__(self, ref: GitHubRepoRef, token: str | None = None) -> Iterator[Checkout]:
        auth = _token_env(token)
        with tempfile.TemporaryDirectory(prefix="codemind-") as temp:
            target = Path(temp) / "repo"
            try:
                self._git(
                    "clone",
                    "--depth",
                    "1",
                    "--single-branch",
                    "--no-tags",
                    "--no-checkout",
                    # git omits blobs of at least this size; larger files are never indexed.
                    f"--filter=blob:limit={self.max_file_bytes + 1}",
                    "--",
                    ref.clone_url,
                    str(target),
                    env=auth,
                )
                rev = "HEAD"
                if self.commit is not None:
                    self._git(
                        "fetch",
                        "--depth",
                        "1",
                        "--no-tags",
                        f"--filter=blob:limit={self.max_file_bytes + 1}",
                        "origin",
                        self.commit,
                        cwd=target,
                        env=auth,
                    )
                    rev = self.commit
                sha = self._git("rev-parse", rev, cwd=target).decode().strip()
                entries = parse_ls_tree(self._git("ls-tree", "-r", "-z", rev, cwd=target))
                missing = parse_missing(
                    self._git("rev-list", "--objects", "--missing=print", rev, cwd=target)
                )
                wanted = select_indexable(entries, missing=missing)
                if wanted:
                    self._git(
                        "checkout",
                        rev,
                        "--pathspec-from-file=-",
                        "--pathspec-file-nul",
                        cwd=target,
                        stdin=b"\0".join(
                            b":(literal)" + p.encode("utf-8", "surrogateescape") for p in wanted
                        ),
                        env=auth,
                    )
            except subprocess.TimeoutExpired as exc:
                raise FetchError("Cloning timed out; the repository may be too large.") from exc
            except subprocess.CalledProcessError as exc:
                stderr = (
                    exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else exc.stderr
                )
                raise FetchError(_classify_clone_error(stderr or "")) from exc
            except FileNotFoundError as exc:
                raise FetchError("git is not installed on the indexing worker.") from exc
            yield Checkout(root=target, commit_sha=sha)
