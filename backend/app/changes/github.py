"""Pull requests, comparisons and file contents from GitHub, for public repositories.

Unauthenticated requests are limited by GitHub to 60 an hour per IP address; set GITHUB_TOKEN
(a token with no scopes is enough for public repositories) to raise that to 5,000. File contents
come from raw.githubusercontent.com, which does not count against the API limit.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import quote

import httpx

API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
MAX_FILE_BYTES = 1_000_000
PAGE = 100
MAX_PAGES = 30  # GitHub lists at most 3,000 files of a pull request
COMPARE_FILE_LIMIT = 300  # and at most 300 of a comparison
CONNECT_RETRIES = 2

RemoteStatus = Literal["added", "modified", "removed", "renamed"]


class GitHubError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class RemoteFile:
    path: str
    status: RemoteStatus
    previous_path: str | None
    patch: str | None  # absent for binary files and very large diffs
    additions: int
    deletions: int


@dataclass(frozen=True)
class ChangeSet:
    base_sha: str  # the merge base: what the diff is relative to
    head_sha: str
    base_repo: str  # owner/name
    head_repo: str  # owner/name the head commit lives in (a fork for pull requests from forks)
    files: list[RemoteFile]
    url: str
    title: str | None = None
    number: int | None = None
    truncated: bool = False  # GitHub did not list every changed file
    # Pull requests only: open | closed | merged, when it was opened, and its base branch.
    state: str | None = None
    created_at: str | None = None
    base_ref: str | None = None


def _status(raw: str) -> RemoteStatus:
    # GitHub also reports "copied" (a new file), "changed" (mode only) and "unchanged".
    if raw in ("added", "copied"):
        return "added"
    if raw in ("removed", "renamed"):
        return raw  # type: ignore[return-value]
    return "modified"


def _file(raw: dict[str, Any]) -> RemoteFile:
    return RemoteFile(
        path=raw["filename"],
        status=_status(raw.get("status", "modified")),
        previous_path=raw.get("previous_filename"),
        patch=raw.get("patch"),
        additions=int(raw.get("additions", 0)),
        deletions=int(raw.get("deletions", 0)),
    )


class GitHubClient:
    def __init__(
        self, token: str = "", timeout: float = 15.0, transport: httpx.BaseTransport | None = None
    ) -> None:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "CodeMind",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        # Retries apply to failed connections only, never to requests GitHub answered.
        transport = transport or httpx.HTTPTransport(retries=CONNECT_RETRIES)
        self._transport, self._timeout = transport, timeout
        # httpx drops the Authorization header on redirects to another host.
        self._http = httpx.Client(
            headers=headers, timeout=timeout, transport=transport, follow_redirects=True
        )

    def with_token(self, token: str) -> GitHubClient:
        """A client for the same transport that authenticates with `token` (e.g. a GitHub App
        installation token, for a private repository). Closing this client closes it too."""
        return GitHubClient(token, self._timeout, self._transport)

    def close(self) -> None:
        self._http.close()

    def _get(
        self, url: str, params: dict[str, Any] | None = None, accept: str | None = None
    ) -> httpx.Response:
        try:
            response = self._http.get(url, params=params, headers={"Accept": accept} if accept else None)
        except httpx.HTTPError as exc:
            raise GitHubError(502, f"GitHub could not be reached ({type(exc).__name__}).") from exc
        if response.status_code == 404 or response.status_code == 422:
            raise GitHubError(404, "Not found on GitHub. Check the number or the commits.")
        if response.status_code == 429 or (
            response.status_code == 403 and response.headers.get("x-ratelimit-remaining") == "0"
        ):
            raise GitHubError(
                429, "GitHub's API rate limit was reached. Try again later, or set GITHUB_TOKEN."
            )
        if response.status_code >= 400:
            raise GitHubError(502, f"GitHub answered {response.status_code}.")
        return response

    def _json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        return self._get(url, params).json()

    def _merge_base(self, repo: str, base: str, head: str) -> tuple[str, dict[str, Any]]:
        data = self._json(f"{API}/repos/{repo}/compare/{quote(base, safe='')}...{quote(head, safe='')}")
        return data["merge_base_commit"]["sha"], data

    def pull_request(self, repo: str, number: int) -> ChangeSet:
        pr = self._json(f"{API}/repos/{repo}/pulls/{number}")
        head_sha: str = pr["head"]["sha"]
        # The files' patches are relative to the merge base, not to the base branch's tip.
        merge_base, _ = self._merge_base(repo, pr["base"]["sha"], head_sha)
        files: list[RemoteFile] = []
        for page in range(1, MAX_PAGES + 1):
            batch = self._json(f"{API}/repos/{repo}/pulls/{number}/files", {"per_page": PAGE, "page": page})
            files += [_file(f) for f in batch]
            if len(batch) < PAGE:
                break
        head_repo = (pr["head"].get("repo") or {}).get("full_name") or repo
        return ChangeSet(
            base_sha=merge_base,
            head_sha=head_sha,
            base_repo=repo,
            head_repo=head_repo,
            files=files,
            url=pr["html_url"],
            title=pr.get("title"),
            number=number,
            truncated=int(pr.get("changed_files", len(files))) > len(files),
            state="merged" if pr.get("merged") else pr.get("state"),
            created_at=pr.get("created_at"),
            base_ref=(pr.get("base") or {}).get("ref"),
        )

    def compare(self, repo: str, base: str, head: str) -> ChangeSet:
        head_sha = self._get(
            f"{API}/repos/{repo}/commits/{quote(head, safe='')}", accept="application/vnd.github.sha"
        ).text.strip()
        merge_base, data = self._merge_base(repo, base, head_sha)
        files = [_file(f) for f in data.get("files", [])]
        return ChangeSet(
            base_sha=merge_base,
            head_sha=head_sha,
            base_repo=repo,
            head_repo=repo,
            files=files,
            url=data.get("html_url") or f"https://github.com/{repo}/compare/{base}...{head}",
            truncated=len(files) >= COMPARE_FILE_LIMIT,
        )

    def distance(self, repo: str, base: str, head: str) -> tuple[int, int]:
        """(commits in head not in base, commits in base not in head)."""
        data = self._json(f"{API}/repos/{repo}/compare/{quote(base, safe='')}...{quote(head, safe='')}")
        return int(data.get("ahead_by", 0)), int(data.get("behind_by", 0))

    def file(self, repo: str, sha: str, path: str) -> str | None:
        """The file's text at a commit; None if it is missing, binary or too large."""
        try:
            response = self._http.get(f"{RAW}/{repo}/{sha}/{quote(path)}")
        except httpx.HTTPError as exc:
            raise GitHubError(502, f"GitHub could not be reached ({type(exc).__name__}).") from exc
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            raise GitHubError(502, f"GitHub answered {response.status_code} for {path}.")
        data = response.content
        if len(data) > MAX_FILE_BYTES or b"\0" in data[:8000]:
            return None
        return data.decode("utf-8", errors="replace")
