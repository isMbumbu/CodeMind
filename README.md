# CodeMind

CodeMind is a codebase intelligence platform. Connect a **public GitHub repository** and CodeMind
indexes it at a specific commit. Ask questions and get answers grounded in retrieved code, with file
paths, line ranges, and GitHub permalinks.

> **Status: in active development.** This README describes what is implemented today. Planned work
> is listed under [Roadmap](#roadmap) and is not claimed as working.

## What works today

- **Safe repository ingestion.** Shallow clone of the default branch, pinned to its commit SHA.
  The clone is hardened: symlinks are never followed, local transports are refused, credential
  prompts are disabled and LFS blobs are skipped. Files are filtered by an allowlist of languages;
  dependency and build directories, lock files, binaries and minified code are skipped.
- **Token-aware chunking.** Overlapping line windows are bounded by both line count and token
  count. Each chunk keeps exact 1-indexed line ranges.
- **Batched embeddings.** Requests to OpenAI respect per-input and per-request token limits and
  retry with backoff.
- **Background indexing.** Celery and Redis run the jobs, with live progress
  (`queued → cloning → parsing → embedding → succeeded/failed`), idempotent submission, re-indexing
  and deletion.
- **PostgreSQL as the source of truth.** It stores files and chunks at the indexed commit. Qdrant
  is a derived index scoped by `repository_id` (see [ADR 0002](docs/decisions/0002-postgres-source-of-truth.md)).
- **Grounded Q&A.** Answers come from vector search plus a prompt-grounded answer. When nothing
  relevant is found, CodeMind says so without calling the model. Citations link to the exact lines
  on GitHub.
- **Operations.** Alembic migrations, request IDs and structured logs, and a readiness endpoint that
  checks PostgreSQL, Qdrant, Redis and API key configuration.

## Architecture

```mermaid
flowchart LR
  U[Developer] --> W[Next.js UI]
  W -->|REST| A[FastAPI]
  A -->|enqueue job| R[(Redis)]
  R --> K[Celery worker]
  K -->|shallow clone| G[GitHub]
  K -->|files, chunks, job state| P[(PostgreSQL)]
  K -->|embeddings| O[OpenAI]
  K -->|vectors| Q[(Qdrant)]
  A -->|search| Q
  A -->|hydrate chunks| P
  A -->|answer| O
```

```
backend/app/
  api/          routes (repositories, jobs, chat, health) and request/response schemas
  ingestion/    urls → fetch (git) → files (filters) → chunking (+ tokens) → pipeline
  embeddings/   Embedder protocol and the OpenAI implementation
  vectorstore/  Qdrant wrapper; every query is filtered by repository_id
  retrieval/    semantic search hydrated from PostgreSQL
  answering/    ChatModel protocol, OpenAI implementation, grounded answering
  worker/       Celery app, tasks, dispatcher
  db/           SQLAlchemy models and session
  core/         settings, logging, providers
```

Design decisions are recorded in [`docs/decisions`](docs/decisions).

## Quick start (Docker)

Requirements: Docker with Compose, and an OpenAI API key.

```bash
cp .env.example .env          # then set OPENAI_API_KEY
docker compose up --build     # api, worker, postgres, redis, qdrant
```

- API docs: <http://localhost:8000/docs>
- Readiness: <http://localhost:8000/health/ready>
- Qdrant dashboard: <http://localhost:6333/dashboard>

In a second terminal, start the frontend:

```bash
cd frontend && npm install && npm run dev
```

Open <http://localhost:3000>, paste a public GitHub URL (for example `https://github.com/pallets/click`)
and watch the indexing progress. Ask questions once the repository shows as indexed.

## Development

The backend requires Python 3.12.

```bash
cd backend
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest              # offline: fake embedder, in-memory Qdrant, SQLite
ruff check . && ruff format --check . && mypy app
```

For the frontend:

```bash
cd frontend
npm test            # Vitest + Testing Library: citation parsing, composer, conversations, rendering
npm run lint && npm run typecheck && npm run build
```

To run the API and worker against the Compose services:

```bash
cp .env.example .env    # in backend/; set OPENAI_API_KEY
alembic upgrade head
uvicorn app.main:app --reload
celery -A app.worker.celery_app worker --loglevel=INFO
```

## API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/repositories` `{url}` | Register a repository and queue indexing. Returns `202` with `{repository, job}` |
| `GET` | `/api/repositories` | List repositories with their latest job |
| `GET` | `/api/repositories/{id}` | Get one repository |
| `POST` | `/api/repositories/{id}/reindex` | Queue a fresh index of the default branch |
| `DELETE` | `/api/repositories/{id}` | Delete rows and vectors |
| `GET` | `/api/jobs/{id}` | Job status and progress |
| `POST` | `/api/chat` `{repository_id, question}` | Grounded answer with citations |
| `GET` | `/health`, `/health/ready` | Liveness and dependency readiness |

## Configuration

See [`backend/.env.example`](backend/.env.example) for every setting and its default. Main
settings:

- `OPENAI_API_KEY` (required), `EMBEDDING_MODEL`, `CHAT_MODEL`
- `CHUNK_LINES`, `CHUNK_OVERLAP`, `CHUNK_MAX_TOKENS`
- Safety limits: `MAX_FILE_BYTES`, `MAX_FILES`, `MAX_CHUNKS`
- Retrieval: `RETRIEVAL_TOP_K`, `MIN_RELEVANCE_SCORE`. The threshold has not been calibrated yet;
  it will be measured once the evaluation harness exists.

## Known limitations

- Public GitHub repositories only. No authentication or per-user isolation yet, so do not expose
  this deployment publicly.
- Retrieval is vector-only, and chunks are line windows rather than functions or classes.
- Citations list every chunk that was retrieved. The answer's inline references are not yet
  verified against them.
- No retrieval or answer-quality numbers are published yet, because the evaluation harness does not
  exist yet.

## Roadmap

1. **Code intelligence:** tree-sitter symbol chunking (Python and TypeScript first); a symbol,
   import and reference graph in PostgreSQL; hybrid keyword and vector retrieval.
2. **Agent:** OpenAI tool calling over `search_code`, `read_file`, `find_symbol`, `find_references`
   and `get_dependencies`; citation verification; an "insufficient evidence" fallback; architecture,
   flow tracing, bug analysis and test generation modes.
3. **Evaluation:** a labelled question set on pinned repositories, measuring retrieval recall@k and
   MRR, citation validity and refusal accuracy. Only measured results will be reported here.
4. **Launch:** authentication and data isolation, rate limits, frontend components, CI, and the
   full stack in Compose.

## License

No license has been selected yet.
