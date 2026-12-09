from celery import Celery
from celery.signals import setup_logging, worker_ready

from app.core.config import get_settings
from app.core.logging import configure_logging

settings = get_settings()

celery_app = Celery("codemind", broker=settings.redis_url, include=["app.worker.tasks"])
celery_app.conf.update(
    task_acks_late=True,  # a job interrupted by a worker crash is redelivered...
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,  # ...and long indexing jobs are not hoarded by one worker
    task_ignore_result=True,  # job state lives in PostgreSQL, not in a Celery result backend
    broker_connection_retry_on_startup=True,
)


@setup_logging.connect
def _configure_logging(**_: object) -> None:
    configure_logging(settings.log_level)


@worker_ready.connect
def _recover_interrupted_jobs(**_: object) -> None:
    if not settings.recover_jobs_on_worker_start:
        return
    # Imported here: the pipeline pulls in the database layer, which the signal module should not.
    from app.db.session import get_session_factory
    from app.ingestion.pipeline import recover_interrupted_jobs

    recover_interrupted_jobs(get_session_factory())
