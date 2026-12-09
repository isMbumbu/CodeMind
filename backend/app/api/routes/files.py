"""Read-only access to the indexed source files: the file explorer and file viewer in the UI.

Files come from the repository's active snapshot in PostgreSQL, so they always match the
commit the answers cite.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.schemas import SourceFileContent, SourceFileOut
from app.db.models import Repository, SourceFile
from app.db.session import get_db

router = APIRouter(tags=["files"])


def _repo_or_404(db: Session, repository_id: uuid.UUID) -> Repository:
    repo = db.get(Repository, repository_id)
    if repo is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Repository not found.")
    return repo


@router.get("/repositories/{repository_id}/files", response_model=list[SourceFileOut])
def list_files(repository_id: uuid.UUID, db: Session = Depends(get_db)) -> list[SourceFileOut]:
    """Every indexed file (path, language, size), sorted by path. Content is not included."""
    repo = _repo_or_404(db, repository_id)
    if repo.active_snapshot_id is None:
        return []
    rows = db.execute(
        select(SourceFile.path, SourceFile.language, SourceFile.size_bytes, SourceFile.line_count)
        .where(SourceFile.repository_id == repository_id, SourceFile.snapshot_id == repo.active_snapshot_id)
        .order_by(SourceFile.path)
    ).all()
    return [SourceFileOut.model_validate(row) for row in rows]


@router.get("/repositories/{repository_id}/file", response_model=SourceFileContent)
def get_file(
    repository_id: uuid.UUID,
    path: str = Query(min_length=1, max_length=1000),
    db: Session = Depends(get_db),
) -> SourceFileContent:
    repo = _repo_or_404(db, repository_id)
    source = db.scalar(
        select(SourceFile).where(
            SourceFile.repository_id == repository_id,
            SourceFile.snapshot_id == repo.active_snapshot_id,
            SourceFile.path == path,
        )
    )
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File is not in the index.")
    url = f"{repo.source_url}/blob/{repo.commit_sha}/{source.path}" if repo.commit_sha else None
    return SourceFileContent(
        path=source.path,
        language=source.language,
        size_bytes=source.size_bytes,
        line_count=source.line_count,
        content=source.content,
        url=url,
    )
