import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_viewer, rate_limit, readable_repository, require_user
from app.api.schemas import CreateRepositoryRequest, IndexingAccepted, JobOut, RepositoryOut, SnapshotOut
from app.auth.service import Viewer
from app.core.config import Settings, get_settings
from app.core.providers import get_vector_store
from app.db.models import IndexJob, JobStatus, Repository, Snapshot, utcnow
from app.db.session import get_db
from app.ingestion.urls import InvalidRepositoryUrl, parse_github_url
from app.vectorstore.qdrant_store import QdrantVectorStore
from app.worker.dispatch import JobDispatcher, get_job_dispatcher

logger = logging.getLogger(__name__)
router = APIRouter(tags=["repositories"])


def _latest_job(db: Session, repository_id: uuid.UUID) -> IndexJob | None:
    return db.scalars(
        select(IndexJob)
        .where(IndexJob.repository_id == repository_id)
        .order_by(IndexJob.created_at.desc())
        .limit(1)
    ).first()


def repo_out(db: Session, repo: Repository, viewer: Viewer, settings: Settings) -> RepositoryOut:
    out = RepositoryOut.model_validate(repo)
    out.is_demo = repo.demo and not viewer.local
    out.can_manage = viewer.can_manage(repo)
    out.answers_available = not repo.private or settings.chat_is_local
    job = _latest_job(db, repo.id)
    out.latest_job = JobOut.model_validate(job) if job else None
    snapshot = db.get(Snapshot, repo.active_snapshot_id) if repo.active_snapshot_id else None
    out.search_mode = "none" if snapshot is None else "semantic" if snapshot.semantic_ready else "keyword"
    return out


def check_repository_cap(db: Session, viewer: Viewer, settings: Settings) -> None:
    """Indexing costs storage and compute: each user may keep MAX_REPOSITORIES_PER_USER (admins
    and local mode excepted). Re-indexing an existing repository is not affected."""
    if viewer.user is None or viewer.admin or viewer.local:
        return
    owned = db.scalar(
        select(func.count()).select_from(Repository).where(Repository.owner_id == viewer.user.id)
    )
    if (owned or 0) >= settings.max_repositories_per_user:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            {
                "code": "repository_limit",
                "message": f"You have {owned} repositories, the most an account can keep."
                " Delete one to add another.",
            },
        )


def _manageable(db: Session, viewer: Viewer, settings: Settings, repository_id: uuid.UUID) -> Repository:
    repo = readable_repository(db, viewer, repository_id)
    if not viewer.can_manage(repo):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the repository's owner can change it.")
    return repo


def start_indexing(db: Session, repo: Repository, dispatcher: JobDispatcher) -> IndexJob:
    """Queue a job unless one is already active for this repository (idempotent)."""
    latest = _latest_job(db, repo.id)
    if latest is not None and JobStatus(latest.status).is_active:
        return latest
    job = IndexJob(repository_id=repo.id, status=JobStatus.QUEUED)
    db.add(job)
    db.commit()
    try:
        dispatcher.dispatch(job.id)
    except Exception as exc:
        logger.exception("Could not enqueue index job %s", job.id)
        job.status, job.error, job.finished_at = JobStatus.FAILED, "Could not queue the job.", utcnow()
        db.commit()
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "The indexing queue is unavailable. Try again shortly."
        ) from exc
    return job


@router.post(
    "/repositories",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=IndexingAccepted,
    dependencies=[Depends(rate_limit("indexing"))],
)
def create_repository(
    request: CreateRepositoryRequest,
    db: Session = Depends(get_db),
    dispatcher: JobDispatcher = Depends(get_job_dispatcher),
    viewer: Viewer = Depends(require_user),
    settings: Settings = Depends(get_settings),
) -> IndexingAccepted:
    try:
        ref = parse_github_url(request.url)
    except InvalidRepositoryUrl as exc:
        raise HTTPException(422, str(exc)) from exc
    # Each user has their own copy (indexes are not shared). In local mode repositories have no
    # owner, as before sign-in existed.
    owner_id = viewer.user.id if viewer.user else None
    owner_filter = Repository.owner_id == owner_id if owner_id else Repository.owner_id.is_(None)
    repo = db.scalars(select(Repository).where(Repository.full_name == ref.full_name, owner_filter)).first()
    if repo is None:
        check_repository_cap(db, viewer, settings)
        repo = Repository(owner_id=owner_id, full_name=ref.full_name, name=ref.name, source_url=ref.html_url)
        db.add(repo)
        db.commit()
    job = start_indexing(db, repo, dispatcher)
    return IndexingAccepted(repository=repo_out(db, repo, viewer, settings), job=JobOut.model_validate(job))


@router.get("/repositories", response_model=list[RepositoryOut])
def list_repositories(
    db: Session = Depends(get_db),
    viewer: Viewer = Depends(get_viewer),
    settings: Settings = Depends(get_settings),
) -> list[RepositoryOut]:
    """The viewer's own repositories, then the demos everyone can read (admins also see repositories
    without an owner, so they can publish or delete them)."""
    query = select(Repository).order_by(Repository.demo, Repository.created_at.desc())
    if not viewer.local:
        visible: list[ColumnElement[bool]] = [Repository.demo.is_(True)]
        if viewer.user is not None:
            visible.append(Repository.owner_id == viewer.user.id)
            if viewer.admin:
                visible.append(Repository.owner_id.is_(None))
        query = query.where(or_(*visible))
    return [repo_out(db, r, viewer, settings) for r in db.scalars(query).all()]


class DemoRequest(BaseModel):
    demo: bool


@router.post("/repositories/{repository_id}/demo", response_model=RepositoryOut)
def set_demo(
    repository_id: uuid.UUID,
    request: DemoRequest,
    db: Session = Depends(get_db),
    viewer: Viewer = Depends(get_viewer),
    settings: Settings = Depends(get_settings),
) -> RepositoryOut:
    """Publish a repository to everyone as a demo, or stop. Admins only; never a private one."""
    repo = readable_repository(db, viewer, repository_id)
    if not viewer.admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only an admin can publish demos.")
    if request.demo and repo.private:
        raise HTTPException(status.HTTP_409_CONFLICT, "A private repository can never be a demo.")
    repo.demo = request.demo
    db.commit()
    logger.info(
        "%s %s demo %s",
        viewer.user.login if viewer.user else "?",
        "published" if request.demo else "withdrew",
        repo.full_name,
    )
    return repo_out(db, repo, viewer, settings)


@router.get("/repositories/{repository_id}", response_model=RepositoryOut)
def get_repository(
    repository_id: uuid.UUID,
    db: Session = Depends(get_db),
    viewer: Viewer = Depends(get_viewer),
    settings: Settings = Depends(get_settings),
) -> RepositoryOut:
    return repo_out(db, readable_repository(db, viewer, repository_id), viewer, settings)


@router.get("/repositories/{repository_id}/snapshots", response_model=list[SnapshotOut])
def list_snapshots(
    repository_id: uuid.UUID, db: Session = Depends(get_db), viewer: Viewer = Depends(get_viewer)
) -> list[SnapshotOut]:
    """Indexed commits kept for the repository, newest first. Building snapshots are included
    while a job runs; `active` marks the one being served."""
    repo = readable_repository(db, viewer, repository_id)
    rows = db.scalars(
        select(Snapshot).where(Snapshot.repository_id == repo.id).order_by(Snapshot.created_at.desc())
    ).all()
    return [
        SnapshotOut.model_validate(row).model_copy(update={"active": row.id == repo.active_snapshot_id})
        for row in rows
    ]


@router.post(
    "/repositories/{repository_id}/reindex",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=IndexingAccepted,
    dependencies=[Depends(rate_limit("indexing"))],
)
def reindex_repository(
    repository_id: uuid.UUID,
    db: Session = Depends(get_db),
    dispatcher: JobDispatcher = Depends(get_job_dispatcher),
    viewer: Viewer = Depends(require_user),
    settings: Settings = Depends(get_settings),
) -> IndexingAccepted:
    repo = _manageable(db, viewer, settings, repository_id)
    job = start_indexing(db, repo, dispatcher)
    return IndexingAccepted(repository=repo_out(db, repo, viewer, settings), job=JobOut.model_validate(job))


@router.delete("/repositories/{repository_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_repository(
    repository_id: uuid.UUID,
    db: Session = Depends(get_db),
    store: QdrantVectorStore = Depends(get_vector_store),
    viewer: Viewer = Depends(require_user),
    settings: Settings = Depends(get_settings),
) -> Response:
    repo = _manageable(db, viewer, settings, repository_id)
    latest = _latest_job(db, repo.id)
    if latest is not None and JobStatus(latest.status).is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "Wait for the running index job to finish.")
    store.delete_repository(repo.id)
    db.delete(repo)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/jobs/{job_id}", response_model=JobOut, tags=["jobs"])
def get_job(job_id: uuid.UUID, db: Session = Depends(get_db), viewer: Viewer = Depends(get_viewer)) -> JobOut:
    job = db.get(IndexJob, job_id)
    if job is None or not viewer.can_read(job.repository):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found.")
    return JobOut.model_validate(job)
