# CodeMind

CodeMind is a codebase intelligence MVP. Connect a **public GitHub repository**, index readable source files, then ask questions answered from retrieved code excerpts with file and line citations.

> The starter currently implements the ingestion and grounded Q&A foundation. Authentication, private GitHub OAuth, ZIP uploads, background workers, evaluation tooling, deployment, and the four additional developer tools are planned follow-up work.

## Features in this starter

- Public GitHub repository clone and source file filtering
- Line-aware source chunking with configurable chunk size and overlap
- OpenAI embeddings stored in Qdrant
- Similarity search scoped to the selected repository
- OpenAI answers grounded in retrieved excerpts, with citation cards
- PostgreSQL repository records and indexing metadata
- Next.js + TypeScript workspace interface
- Docker Compose for API, PostgreSQL, and Qdrant

## Architecture

```mermaid
flowchart LR
  U[Developer] --> W[Next.js UI]
  W --> A[FastAPI]
  A -->|clone and extract| G[Public GitHub]
  A -->|repo metadata| P[(PostgreSQL)]
  A -->|embeddings and retrieval| Q[(Qdrant)]
  A -->|embeddings and grounded completion| O[OpenAI API]
```

The API clones repositories into a temporary directory, skips common generated and binary content, splits text by lines, and writes vectors with repository URL, path, line range, and source text as payload. During chat it searches only the selected repository and returns the retrieved excerpts as citations.

## Quick start with Docker

Requirements: Docker Compose, an OpenAI API key, and GitHub access to the public repository you want to index.

```bash
cp .env.example .env
# Add your OPENAI_API_KEY to .env
docker compose up --build
```

API docs: <http://localhost:8000/docs>  
Health check: <http://localhost:8000/health>  
Qdrant dashboard: <http://localhost:6333/dashboard>

In a second terminal, start the frontend:

```bash
cd frontend
npm install
npm run dev
```

Open <http://localhost:3000>. Enter a public GitHub HTTPS URL, wait for indexing to finish, and ask a repository question. The frontend expects the API at `http://localhost:8000`; set `NEXT_PUBLIC_API_URL` if it is elsewhere.

## Run the API without Docker

Start PostgreSQL and Qdrant separately, then install backend dependencies:

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export DATABASE_URL='postgresql+psycopg://codemind:codemind@localhost:5432/codemind'
export QDRANT_URL='http://localhost:6333'
export OPENAI_API_KEY='your-key'
uvicorn app.main:app --reload
```

## API overview

### Index a repository

```bash
curl -X POST http://localhost:8000/api/repositories \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://github.com/psf/requests"}'
```

### List indexed repositories

```bash
curl http://localhost:8000/api/repositories
```

### Ask a question

```bash
curl -X POST http://localhost:8000/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"repo_url":"https://github.com/psf/requests","question":"Where are HTTP sessions implemented?"}'
```

The chat response contains `answer` and a `citations` array with `path`, `start_line`, `end_line`, relevance score, and retrieved snippet. If retrieval finds no sufficiently relevant chunks, the API returns an explicit no-answer response.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | empty | Embeddings and grounded answers; required for indexing and chat |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | OpenAI embedding model |
| `CHAT_MODEL` | `gpt-4o-mini` | OpenAI answer model |
| `DATABASE_URL` | local PostgreSQL URL | SQLAlchemy connection string |
| `QDRANT_URL` | `http://localhost:6333` | Qdrant endpoint |
| `QDRANT_COLLECTION` | `code_chunks` | Vector collection name |
| `CHUNK_SIZE` | `100` | Source lines per chunk |
| `CHUNK_OVERLAP` | `15` | Overlapping source lines |
| `MAX_FILE_BYTES` | `1000000` | Skip larger files |
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000` | Browser-visible API base URL |

## Four-day build plan

1. **Ingestion:** repository ownership, ZIP uploads, robust filters, indexing status, and background job processing.
2. **RAG engine:** retrieval evaluation, prompt/version tracking, threshold calibration, and citation verification.
3. **Developer tools:** architecture explorer, code explanation, dependency/reference tracing, bug analysis, and test generation. Tools must call real repository functions.
4. **Launch:** authentication and ownership checks, tests, production configuration, deployment, screenshots, and demo recording.

## Current MVP limits

- Public repositories only; do not submit secrets or private source code.
- Indexing currently runs in the API request and can take a while for large repositories.
- No user authentication or repository ownership model yet.
- No automatic refresh/re-indexing or deletion endpoint yet.
- Qdrant payloads use repository URLs as scope; this starter is for a single-user local MVP.
- The similarity threshold and chunking defaults need evaluation against representative repositories before performance claims.

## Suggested next steps

- Add Celery + Redis for asynchronous indexing and progress tracking.
- Add GitHub OAuth, ZIP upload, auth, and per-user repository authorization.
- Add tests for filtering, chunk boundaries, indexing, retrieval, and grounded citations.
- Add symbol-aware chunking and code-aware reference lookup.
- Run the provided 20-question evaluation set and report measured retrieval and answer quality.

## License

No license has been selected yet. Add one before distributing this project.
