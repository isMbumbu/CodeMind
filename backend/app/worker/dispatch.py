import uuid
from typing import Protocol


class JobDispatcher(Protocol):
    def dispatch(self, job_id: uuid.UUID) -> None: ...


class CeleryJobDispatcher:
    def dispatch(self, job_id: uuid.UUID) -> None:
        # Imported lazily so the API process does not need a broker connection at import time.
        from app.worker.tasks import index_repository

        index_repository.delay(str(job_id))


def get_job_dispatcher() -> JobDispatcher:
    return CeleryJobDispatcher()
