import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.schemas import CreateRepositoryRequest, IndexingAccepted, JobOut, RepositoryOut, SnapshotOut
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


def _repo_out(db: Session, repo: Repository) -> RepositoryOut:
    out = RepositoryOut.model_validate(repo)
    job = _latest_job(db, repo.id)
    out.latest_job = JobOut.model_validate(job) if job else None
    snapshot = db.get(Snapshot, repo.active_snapshot_id) if repo.active_snapshot_id else None
    out.search_mode = "none" if snapshot is None else "semantic" if snapshot.semantic_ready else "keyword"
    return out


def _get_repo_or_404(db: Session, repository_id: uuid.UUID) -> Repository:
    repo = db.get(Repository, repository_id)
    if repo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Repository not found.")
    return repo


def _start_indexing(db: Session, repo: Repository, dispatcher: JobDispatcher) -> IndexJob:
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


@router.post("/repositories", status_code=status.HTTP_202_ACCEPTED, response_model=IndexingAccepted)
def create_repository(
    request: CreateRepositoryRequest,
    db: Session = Depends(get_db),
    dispatcher: JobDispatcher = Depends(get_job_dispatcher),
) -> IndexingAccepted:
    try:
        ref = parse_github_url(request.url)
    except InvalidRepositoryUrl as exc:
        raise HTTPException(422, str(exc)) from exc
    repo = db.scalars(select(Repository).where(Repository.full_name == ref.full_name)).first()
    if repo is None:
        repo = Repository(full_name=ref.full_name, name=ref.name, source_url=ref.html_url)
        db.add(repo)
        db.commit()
    job = _start_indexing(db, repo, dispatcher)
    return IndexingAccepted(repository=_repo_out(db, repo), job=JobOut.model_validate(job))


@router.get("/repositories", response_model=list[RepositoryOut])
def list_repositories(db: Session = Depends(get_db)) -> list[RepositoryOut]:
    repos = db.scalars(select(Repository).order_by(Repository.created_at.desc())).all()
    return [_repo_out(db, r) for r in repos]


@router.get("/repositories/{repository_id}", response_model=RepositoryOut)
def get_repository(repository_id: uuid.UUID, db: Session = Depends(get_db)) -> RepositoryOut:
    return _repo_out(db, _get_repo_or_404(db, repository_id))


@router.get("/repositories/{repository_id}/snapshots", response_model=list[SnapshotOut])
def list_snapshots(repository_id: uuid.UUID, db: Session = Depends(get_db)) -> list[SnapshotOut]:
    """Indexed commits kept for the repository, newest first. Building snapshots are included
    while a job runs; `active` marks the one being served."""
    repo = _get_repo_or_404(db, repository_id)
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
)
def reindex_repository(
    repository_id: uuid.UUID,
    db: Session = Depends(get_db),
    dispatcher: JobDispatcher = Depends(get_job_dispatcher),
) -> IndexingAccepted:
    repo = _get_repo_or_404(db, repository_id)
    job = _start_indexing(db, repo, dispatcher)
    return IndexingAccepted(repository=_repo_out(db, repo), job=JobOut.model_validate(job))


@router.delete("/repositories/{repository_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_repository(
    repository_id: uuid.UUID,
    db: Session = Depends(get_db),
    store: QdrantVectorStore = Depends(get_vector_store),
) -> Response:
    repo = _get_repo_or_404(db, repository_id)
    latest = _latest_job(db, repo.id)
    if latest is not None and JobStatus(latest.status).is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "Wait for the running index job to finish.")
    store.delete_repository(repo.id)
    db.delete(repo)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/jobs/{job_id}", response_model=JobOut, tags=["jobs"])
def get_job(job_id: uuid.UUID, db: Session = Depends(get_db)) -> JobOut:
    job = db.get(IndexJob, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found.")
    return JobOut.model_validate(job)
