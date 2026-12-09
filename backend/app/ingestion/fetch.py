"""Fetching repository sources. The pipeline depends on the `RepositoryFetcher` protocol so tests
can supply a local directory instead of cloning from GitHub."""

import os
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.ingestion.urls import GitHubRepoRef


class FetchError(Exception):
    """A user-facing failure to obtain the repository sources."""


@dataclass(frozen=True)
class Checkout:
    root: Path
    commit_sha: str


class RepositoryFetcher(Protocol):
    def __call__(self, ref: GitHubRepoRef) -> AbstractContextManager[Checkout]: ...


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
}


def _classify_clone_error(stderr: str) -> str:
    lowered = stderr.lower()
    if "not found" in lowered or "could not read username" in lowered or "authentication" in lowered:
        return "Repository not found, or it is not public."
    if "timed out" in lowered or "could not resolve host" in lowered:
        return "Could not reach GitHub. Try again shortly."
    return "Could not clone the repository."


class GitCloneFetcher:
    def __init__(self, timeout_seconds: int = 180) -> None:
        self.timeout_seconds = timeout_seconds

    @contextmanager
    def __call__(self, ref: GitHubRepoRef) -> Iterator[Checkout]:
        env = {**os.environ, **_GIT_ENV}
        with tempfile.TemporaryDirectory(prefix="codemind-") as temp:
            target = Path(temp) / "repo"
            cmd = [
                "git",
                *_GIT_CONFIG,
                "clone",
                "--depth",
                "1",
                "--single-branch",
                "--no-tags",
                "--",
                ref.clone_url,
                str(target),
            ]
            try:
                subprocess.run(
                    cmd,
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_seconds,
                    env=env,
                )
                sha = subprocess.run(
                    ["git", "-C", str(target), "rev-parse", "HEAD"],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    env=env,
                ).stdout.strip()
            except subprocess.TimeoutExpired as exc:
                raise FetchError("Cloning timed out; the repository may be too large.") from exc
            except subprocess.CalledProcessError as exc:
                raise FetchError(_classify_clone_error(exc.stderr or "")) from exc
            except FileNotFoundError as exc:
                raise FetchError("git is not installed on the indexing worker.") from exc
            yield Checkout(root=target, commit_sha=sha)
