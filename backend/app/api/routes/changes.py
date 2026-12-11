"""Change analysis: what a pull request or commit range changes, what that affects, which tests
reach it and which risks static analysis can point to. No language model is called."""

import uuid
from collections.abc import Iterator

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.analysis.graph import is_test_path
from app.api.change_markdown import render
from app.api.change_schemas import (
    ChangedFileOut,
    ChangedSymbolOut,
    ChangeReportOut,
    ChangeRequest,
    CheckItemOut,
    EnvVarOut,
    FileMoveOut,
    FreshnessOut,
    ImportSiteOut,
    ReviewOut,
    RiskOut,
    RouteChangeOut,
)
from app.api.code_schemas import CoveringTestOut, NodeOut
from app.api.deps import rate_limit, readable_repository, require_user
from app.api.graph_out import describe, evidence_out, impact_node_out
from app.auth.service import Viewer
from app.changes.analysis import ChangeReport
from app.changes.github import GitHubClient, GitHubError
from app.changes.review import ImportSite, Review
from app.changes.service import ChangeAnalysis, analyze_remote_change
from app.core.config import Settings, get_settings
from app.core.providers import get_installation_tokens, get_rate_limiter
from app.core.ratelimit import RateLimiter
from app.db.session import get_db
from app.github_app.api import GitHubAppError
from app.github_app.crypto import SecretBoxError
from app.github_app.service import AppNotConfigured, InstallationTokens, InstallationUnavailable

CHANGE_LOCK_SECONDS = 180  # longer than any analysis; released as soon as one ends
router = APIRouter(tags=["change analysis"])

MAX_DIRECT = 20


def get_github(settings: Settings = Depends(get_settings)) -> Iterator[GitHubClient]:
    client = GitHubClient(settings.github_token)
    try:
        yield client
    finally:
        client.close()


@router.post(
    "/repositories/{repository_id}/changes",
    response_model=ChangeReportOut,
    dependencies=[Depends(rate_limit("change_reports"))],
)
def analyze_changes(
    repository_id: uuid.UUID,
    request: ChangeRequest,
    db: Session = Depends(get_db),
    viewer: Viewer = Depends(require_user),
    github: GitHubClient = Depends(get_github),
    settings: Settings = Depends(get_settings),
    tokens: InstallationTokens | None = Depends(get_installation_tokens),
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> ChangeReportOut:
    """Analyse a pull request of the repository, or a comparison of two commits, branches or tags,
    against the repository's indexed snapshot. Signed-in users only (when sign-in is on): each
    analysis spends the server's GitHub rate limit."""
    repo = readable_repository(db, viewer, repository_id)
    if repo.active_snapshot_id is None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"The repository is not ready (status: {repo.status}).")
    if repo.private or repo.installation_id is not None:
        # Read through the GitHub App; the change analysis itself never uses a model.
        if tokens is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "The GitHub App is not enabled on this server.")
        try:
            github = github.with_token(tokens.for_repository(db, repo) or "")
        except (InstallationUnavailable, AppNotConfigured, SecretBoxError, GitHubAppError) as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    # One report at a time per user: each runs for up to a minute and spends GitHub's rate limit.
    lock = settings.limits_enabled and not viewer.admin and not viewer.local
    if lock and not limiter.acquire("change_report", viewer.subject, ttl_seconds=CHANGE_LOCK_SECONDS):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            {
                "code": "busy",
                "message": "A change report of yours is still running. Try again when it finishes.",
            },
            headers={"Retry-After": "10"},
        )
    try:
        try:
            analysis = analyze_remote_change(
                db,
                repo,
                repo.active_snapshot_id,
                github,
                pull_request=request.pull_request,
                base=request.base,
                head=request.head,
                max_files=settings.change_max_files,
            )
        except GitHubError as exc:
            raise HTTPException(exc.status, exc.message) from exc
    finally:
        if lock:
            limiter.release("change_report", viewer.subject)
    out = to_out(analysis)
    out.markdown = render(out, repo.source_url)
    return out


def _node(report: ChangeReport, key: str) -> NodeOut:
    index = report.after if report.after.exists(key) else report.before
    return describe(index, key)


def _review_out(review: Review) -> ReviewOut:
    def site(s: ImportSite) -> ImportSiteOut:
        return ImportSiteOut(path=s.path, line=s.line, specifier=s.specifier)

    f = review.freshness
    return ReviewOut(
        headline=review.headline,
        reasons=review.reasons,
        confirmed=review.confirmed,
        checklist=[
            CheckItemOut(text=c.text, evidence=evidence_out(c.evidence) if c.evidence else None)
            for c in review.checklist
        ],
        moves=[
            FileMoveOut(
                old_path=m.old_path,
                new_path=m.new_path,
                analysed=m.analysed,
                still_importing=[site(s) for s in m.still_importing],
                updated=[site(s) for s in m.updated],
            )
            for m in review.moves
        ],
        freshness=FreshnessOut(
            state=f.state,
            created_at=f.created_at.isoformat() if f.created_at else None,
            age_days=f.age_days(),
            base_ref=f.base_ref,
            commits_behind=f.commits_behind,
            stale=f.stale(),
        ),
        test_files=review.test_files,
        app_shell=review.app_shell,
    )


def to_out(analysis: ChangeAnalysis) -> ChangeReportOut:
    report, cs = analysis.report, analysis.change_set
    after, before = report.after, report.before
    symbols = []
    for s in report.symbols:
        index = before if s.change == "removed" else after
        symbols.append(
            ChangedSymbolOut(
                node=describe(index, s.key),
                change=s.change,
                lines_changed=s.lines_changed,
                signature_before=s.signature_before,
                signature_after=s.signature_after,
                signature_changed=s.signature_changed,
                dependents=len(s.dependents),
                direct_dependents=[impact_node_out(index, n) for n in s.dependents if n.depth == 1][
                    :MAX_DIRECT
                ],
                routes=[r.key for r in s.routes],
                tests=[
                    CoveringTestOut(
                        test_file=t.test_file,
                        covers=describe(index, t.covers),
                        direct=t.direct,
                        evidence=evidence_out(t.evidence),
                        confidence=t.confidence,
                    )
                    for t in s.tests
                ],
                covered=s.covered,
                stale_callers=[impact_node_out(index, n) for n in s.stale_callers],
            )
        )
    return ChangeReportOut(
        kind="pull_request" if cs.number is not None else "compare",
        number=cs.number,
        title=cs.title,
        url=cs.url,
        base_sha=cs.base_sha,
        head_sha=cs.head_sha,
        indexed_sha=analysis.indexed_sha,
        level=analysis.review.level if analysis.review else report.level,
        additions=sum(c.additions for c in report.files),
        deletions=sum(c.deletions for c in report.files),
        files=[
            ChangedFileOut(
                path=c.path,
                status=c.status,
                previous_path=c.previous_path,
                additions=c.additions,
                deletions=c.deletions,
                analysed=c.path in report.analyzed_files or c.base_path in report.analyzed_files,
                test=is_test_path(c.path),
            )
            for c in report.files
        ],
        symbols=symbols,
        module_changes=report.module_lines,
        routes=[
            RouteChangeOut(
                key=r.key,
                method=r.method,
                path=r.path,
                file=r.file,
                line=r.line,
                change=r.change,
                via=r.via,
                callers=[impact_node_out(before if r.change == "removed" else after, n) for n in r.callers],
            )
            for r in report.routes
        ],
        frontend_callers=[impact_node_out(after, n) for n in report.frontend_callers],
        dependents=[impact_node_out(after, n) for n in report.dependents],
        tests_changed=report.tests_changed,
        untested=report.untested,
        new_env=[EnvVarOut(name=name, evidence=evidence_out(e)) for name, e in report.new_env],
        risks=[
            RiskOut(
                level=r.level,
                kind=r.kind,
                message=r.message,
                nodes=[_node(report, k) for k in r.nodes],
                evidence=[evidence_out(e) for e in r.evidence],
            )
            for r in (analysis.review.risks if analysis.review else report.risks)
        ],
        notes=analysis.notes,
        review=_review_out(analysis.review) if analysis.review else None,
        markdown="",
    )
