"""Analyse a pull request or commit range of a repository against its indexed snapshot."""

from __future__ import annotations

import threading
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis.extract import ANALYZED_LANGUAGES
from app.analysis.facts import ANALYZER_VERSION
from app.analysis.service import analyze_file, snapshot_facts
from app.changes.analysis import CONFIG_NAMES, ChangeReport, FileChange, analyze_change
from app.changes.diff import parse_patch
from app.changes.github import ChangeSet, GitHubClient, GitHubError, RemoteFile
from app.changes.review import Freshness, Review, count_test_files, review
from app.db.models import Repository, SourceFile
from app.ingestion.languages import detect_language
from app.ingestion.urls import parse_github_url

FETCH_WORKERS = 8
CACHE_SIZE = 16


@dataclass
class ChangeAnalysis:
    change_set: ChangeSet
    report: ChangeReport
    indexed_sha: str | None
    notes: list[str] = field(default_factory=list)
    review: Review | None = None


def _analysable(path: str | None) -> bool:
    if path is None:
        return False
    return detect_language(path) in ANALYZED_LANGUAGES or path.rsplit("/", 1)[-1] in CONFIG_NAMES


def load_changes(client: GitHubClient, cs: ChangeSet, max_files: int) -> tuple[list[FileChange], list[str]]:
    """The change's files with the contents of those CodeMind analyses, at base and head."""
    notes: list[str] = []
    wanted = [f for f in cs.files if _analysable(f.path) or _analysable(f.previous_path)]
    if len(wanted) > max_files:
        notes.append(
            f"{len(wanted)} changed files can be analysed; only the first {max_files} were. The rest are "
            "listed but not analysed."
        )
        wanted = wanted[:max_files]

    def fetch(f: RemoteFile) -> tuple[str | None, str | None]:
        base = (
            None if f.status == "added" else client.file(cs.base_repo, cs.base_sha, f.previous_path or f.path)
        )
        head = None if f.status == "removed" else client.file(cs.head_repo, cs.head_sha, f.path)
        return base, head

    with ThreadPoolExecutor(FETCH_WORKERS) as pool:
        contents = dict(zip((f.path for f in wanted), pool.map(fetch, wanted), strict=True))

    unreadable: list[str] = []
    changes: list[FileChange] = []
    for f in cs.files:
        base, head = contents.get(f.path, (None, None))
        if f.path in contents and (
            (f.status != "added" and base is None) or (f.status != "removed" and head is None)
        ):
            # Binary, too large or missing on one side: analysing one side alone would report
            # every definition as added or removed.
            unreadable.append(f.path)
            base = head = None
        changes.append(
            FileChange(
                path=f.path,
                status=f.status,
                previous_path=f.previous_path,
                base_content=base,
                head_content=head,
                lines=parse_patch(f.patch) if f.patch is not None else None,
                additions=f.additions,
                deletions=f.deletions,
            )
        )
    if unreadable:
        notes.append(
            f"{len(unreadable)} changed file(s) could not be read from GitHub and were not analysed."
        )
    return changes, notes


def _drift_note(client: GitHubClient, repo: str, indexed: str, base: str) -> str:
    """Files outside the change come from the indexed commit; say how far it is from the base."""
    try:
        ahead, behind = client.distance(repo, indexed, base)
        parts = [f"{ahead} commit(s) behind it"] * bool(ahead) + [f"{behind} commit(s) ahead of it"] * bool(
            behind
        )
        gap = f" ({', '.join(parts)})" if parts else ""
    except GitHubError:
        gap = ""
    return (
        f"Files this change does not touch are read at the indexed commit {indexed[:7]}, not at the change's "
        f"base {base[:7]}{gap}. Code added or changed between the two is missing from dependents, routes "
        "and tests: re-index the repository for an exact report."
    )


def _freshness(client: GitHubClient, repo: str, cs: ChangeSet) -> Freshness:
    """How old the pull request is and how far its base branch has moved since it branched."""
    behind = None
    if cs.base_ref:
        try:
            behind, _ = client.distance(repo, cs.head_sha, cs.base_ref)
        except GitHubError:
            behind = None
    created = datetime.fromisoformat(cs.created_at.replace("Z", "+00:00")) if cs.created_at else None
    return Freshness(cs.state, created, cs.base_ref, behind)


class _Cache:
    def __init__(self, size: int) -> None:
        self._items: OrderedDict[tuple[object, ...], ChangeAnalysis] = OrderedDict()
        self._size = size
        self._lock = threading.Lock()

    def get(self, key: tuple[object, ...]) -> ChangeAnalysis | None:
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key]
            return None

    def put(self, key: tuple[object, ...], value: ChangeAnalysis) -> None:
        with self._lock:
            self._items[key] = value
            self._items.move_to_end(key)
            while len(self._items) > self._size:
                self._items.popitem(last=False)


_cache = _Cache(CACHE_SIZE)


def clear_cache() -> None:
    _cache._items.clear()


def analyze_remote_change(
    db: Session,
    repo: Repository,
    snapshot_id: uuid.UUID,
    client: GitHubClient,
    *,
    pull_request: int | None = None,
    base: str | None = None,
    head: str | None = None,
    max_files: int = 300,
) -> ChangeAnalysis:
    ref = parse_github_url(repo.source_url)
    full_name = f"{ref.owner}/{ref.name}"
    if pull_request is not None:
        cs = client.pull_request(full_name, pull_request)
    else:
        assert base is not None and head is not None
        cs = client.compare(full_name, base, head)

    key = (snapshot_id, cs.base_sha, cs.head_sha, ANALYZER_VERSION, max_files)
    if (cached := _cache.get(key)) is not None:
        return cached

    changes, notes = load_changes(client, cs, max_files)
    facts, configs = snapshot_facts(db, snapshot_id)
    report = analyze_change(facts, configs, changes, analyze_file)

    if repo.commit_sha and repo.commit_sha != cs.base_sha:
        notes.insert(0, _drift_note(client, full_name, repo.commit_sha, cs.base_sha))
    if cs.truncated:
        notes.append(
            f"GitHub listed only {len(cs.files)} of the changed files; the rest are not in this report."
        )
    skipped = [f for f in cs.files if not (_analysable(f.path) or _analysable(f.previous_path))]
    if skipped:
        notes.append(
            f"{len(skipped)} changed file(s) are not code CodeMind analyses (documentation, styles, data, "
            "configuration); they are listed without definitions."
        )
    test_files = count_test_files(
        list(db.scalars(select(SourceFile.path).where(SourceFile.snapshot_id == snapshot_id)))
    )
    result = ChangeAnalysis(
        cs, report, repo.commit_sha, notes, review(report, _freshness(client, full_name, cs), test_files)
    )
    _cache.put(key, result)
    return result
