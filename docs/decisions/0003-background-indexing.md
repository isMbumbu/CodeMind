# ADR 0003: Index repositories in Celery jobs with state in PostgreSQL

**Status:** accepted (2026-12-09)

## Context
Indexing ran inside the HTTP request: minutes of work, browser timeouts, no progress reporting,
and no record of failures.

## Decision
`POST /api/repositories` creates an `index_jobs` row and enqueues a Celery task (Redis broker),
then returns `202`. The worker runs `run_index_job`, committing progress as it goes:
`queued → cloning → parsing → embedding → succeeded | failed`. PostgreSQL is the only place job
state lives; Celery's result backend is disabled.

- **Idempotent:** a repository with an active job reuses that job rather than starting another.
- **Crash-safe:** tasks are acknowledged late. A task redelivered after a worker crash finds its
  job already started, marks it failed with "Indexing was interrupted", and does not leave it
  stuck in a running state.
- **Fails safe:** if a job fails before the old index is replaced (a clone error, for example),
  the repository stays `ready` on its previous commit.
- **Errors are honest:** user-facing failures (not found, limits exceeded, provider errors) are
  stored verbatim. Unexpected errors are logged with a traceback and shown as a generic message.

## Consequences
- The UI polls `GET /api/repositories` while a job is active.
- A job that outlives Redis's visibility timeout (default 1 hour) could be redelivered while it is
  still running. The repository limits keep jobs well under that.
