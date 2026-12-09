import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    repository_id: uuid.UUID
    status: str
    snapshot_id: uuid.UUID | None
    files_indexed: int
    chunks_total: int
    chunks_embedded: int
    files_reused: int = Field(description="Files unchanged since the previous snapshot; not re-embedded")
    chunks_reused: int = Field(description="Chunks whose stored vectors were reused")
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class RepositoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    name: str
    source_url: str
    status: str
    active_snapshot_id: uuid.UUID | None
    commit_sha: str | None
    file_count: int
    chunk_count: int
    created_at: datetime
    indexed_at: datetime | None
    latest_job: JobOut | None = None


class SnapshotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    commit_sha: str
    status: str
    file_count: int
    chunk_count: int
    created_at: datetime
    indexed_at: datetime | None
    active: bool = False


class CreateRepositoryRequest(BaseModel):
    url: str = Field(min_length=10, max_length=300, examples=["https://github.com/psf/requests"])


class IndexingAccepted(BaseModel):
    repository: RepositoryOut
    job: JobOut


class ChatRequest(BaseModel):
    repository_id: uuid.UUID
    question: str = Field(min_length=3, max_length=2000)


class Citation(BaseModel):
    path: str
    start_line: int
    end_line: int
    score: float
    snippet: str
    url: str | None = Field(description="GitHub permalink to the cited lines at the indexed commit")


class ChatResponse(BaseModel):
    answer: str
    citations: list[Citation]
    commit_sha: str | None


class SourceFileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    path: str
    language: str
    size_bytes: int
    line_count: int


class SourceFileContent(SourceFileOut):
    content: str
    url: str | None = Field(description="GitHub permalink to the file at the indexed commit")
