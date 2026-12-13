# CodeMind

CodeMind is an **architecture intelligence and change-risk analysis platform** for GitHub
repositories. It indexes a **public repository** at a specific commit and builds a code graph from
static analysis: definitions, calls, imports, API routes, frontend requests and tests. On that graph
it reports what a pull request changes, what depends on the changed code, which routes, screens and
tests reach it, and what may break, citing the line each finding rests on. Questions about the
codebase are answered from retrieved code with line-level citations.

> **Status: in active development.** This README describes what is implemented today. Planned work
> is listed under [Roadmap](#roadmap) and is not claimed as working.

## What works today

- **Safe repository ingestion.** Shallow clone of the default branch, pinned to its commit SHA.
  The clone is hardened: symlinks are never followed, local transports are refused, credential
  prompts are disabled and LFS blobs are skipped. Files are filtered by an allowlist of languages;
  dependency and build directories, lock files, binaries and minified code are skipped.
- **Token-aware chunking.** Overlapping line windows are bounded by both line count and token
  count. Each chunk keeps exact 1-indexed line ranges.
- **Batched embeddings.** Requests respect per-input and per-request token limits and retry with
  backoff. Works with OpenAI or any OpenAI-compatible server, including free local models via
  Ollama; chat can use a separate provider.
- **Background indexing.** Celery and Redis run the jobs, with live progress
  (`queued → cloning → parsing → embedding → succeeded/failed`), idempotent submission, re-indexing
  and deletion.
- **PostgreSQL as the source of truth.** It stores files and chunks at the indexed commit. Qdrant
  is a derived index scoped by `repository_id` (see [ADR 0002](docs/decisions/0002-postgres-source-of-truth.md)).
- **Change risk for pull requests.** Give a pull request number or link, or two commits, branches
  or tags. CodeMind reads the change from GitHub and builds the code graph before and after it,
  with the rest of the repository taken from the index. It reports:
  - the definitions the change adds, modifies or removes, including changed signatures;
  - what depends on them, up to three steps away, and the API routes and frontend code that reach
    them;
  - which tests reach the changed code, and which changed code no test reaches;
  - risks from fixed rules, each citing its evidence: removed code still in use, moved files still
    imported by their old path, removed routes still requested, requests to missing routes,
    changed signatures whose callers were not updated, migrations, new environment variables and
    dependency changes.

  The report is also produced as Markdown for pasting into the pull request. No language model is
  involved. See [ADR 0009](docs/decisions/0009-change-risk-analysis.md).
- **Grounded Q&A.** Answers come from hybrid search: vector and keyword (BM25) results are fused by
  reciprocal rank. If a question names a definition, the code graph adds its code and callers. The
  answer is then written from those excerpts. When nothing relevant is found, CodeMind says so
  without calling the model. Citations link to the exact lines on GitHub. See
  [ADR 0008](docs/decisions/0008-hybrid-retrieval-and-evaluation.md).
- **Measured, not claimed.** A labelled evaluation (59 retrieval questions, 22 of them held out
  and labelled before the change they measured, and 30 graph targets on two pinned repositories)
  measures each search method and the code graph. On it:
  - hybrid search found the most answers: 54 of 59, against 53 for keyword and 49 for vectors.
    On new CodeMind questions it beat both single methods (12/15, against 10 and 11).
  - naming a definition put a relevant excerpt first in all 13 such questions, against 6 of 13
    without the graph;
  - the graph's caller lists had 92–100% precision and 92–100% recall.

  The sets are small and labelled by one author; [results, failures and caveats](docs/evaluation/README.md).
- **Answers are measured too.** On 25 itsdangerous questions with numbered excerpt lines, 97% of
  citations pointed at code that was sent, and 93% of those that could be checked at the right lines (81% before). 7 of 8
  questions about features the library lacks were declined (read by hand). Two answers wrote
  their references in a form the app cannot link. See [answer evaluation](docs/evaluation/answers/README.md).
- **Code intelligence from static analysis.** Python (`ast`) and JavaScript/TypeScript
  (Tree-sitter) files are parsed into definitions, imports, calls, renders, routes, HTTP requests,
  models and environment reads. These are linked into a graph per indexed commit, with frontend
  requests matched to backend routes. Every relationship cites a file and line, and is marked
  *confirmed* (resolved by the language's rules) or *inferred* (matched by URL or by a unique
  name). On top of the graph:
  - **Change Impact:** what depends on a definition or file, which API routes and frontend code
    reach it, which tests reach it, and which callers no test reaches.
  - **Flow trace:** what a function, component or route runs, across frontend and backend.
  - **Architecture:** routes, package dependencies, and assessments (import cycles, requests to
    missing routes, untested callers, possibly unused code).
  - **Graph-aware chat:** naming a definition in a question brings in its code, its call sites and
    these facts.

  See [ADR 0007](docs/decisions/0007-code-graph.md).
- **Operations.** Alembic migrations, request IDs and structured logs, and a readiness endpoint that
  checks PostgreSQL, Qdrant, Redis and that the model provider actually answers.
- **Developer workspace UI.** A three-panel interface: repository switcher, file explorer and
  recent questions; the conversation, with Markdown, syntax-highlighted code and citation chips;
  and a collapsible context panel showing each retrieved excerpt with its lines and similarity
  score. A repository overview shows index statistics, language mix and structure computed from
  the indexed files, and a file viewer opens any cited lines at the indexed commit. Citations the
  retrieved excerpts do not support are flagged. Works down to phone widths.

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

Requirements: Docker with Compose, plus either free local models (Ollama) or an OpenAI API key.

**Free, local models (no API key).** Install [Ollama](https://ollama.com) and pull an embedding
model and a chat model (about 2.2 GB), then start the stack with the Ollama override:

```bash
ollama pull nomic-embed-text && ollama pull qwen2.5-coder:3b
cp .env.example .env          # selects docker-compose.ollama.yml automatically
docker compose up --build     # frontend, api, worker, postgres, redis, qdrant
```

Answers from a 3B local model are noticeably weaker than from a hosted model; retrieval and
citations work the same way. Set `CHAT_MODEL` to use a larger local model, or `CHAT_BASE_URL` and `CHAT_API_KEY` to answer with a free hosted model (see `.env.example`).

**OpenAI.**

```bash
cp .env.example .env          # comment out COMPOSE_FILE, set OPENAI_API_KEY
docker compose up --build
```

Any other OpenAI-compatible API works through `OPENAI_BASE_URL` (see Configuration).

- App: <http://localhost:3000>
- API docs: <http://localhost:8000/docs>
- Readiness: <http://localhost:8000/health/ready>
- Qdrant dashboard: <http://localhost:6333/dashboard>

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

For the frontend (`npm run dev` serves it with hot reload on port 3000; stop the `frontend`
container first):

```bash
cd frontend
npm install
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
| `POST` | `/api/repositories/{id}/reindex` | Index the default branch's current commit into a new snapshot (unchanged files reuse their vectors) |
| `DELETE` | `/api/repositories/{id}` | Delete rows and vectors |
| `GET` | `/api/jobs/{id}` | Job status and progress |
| `GET` | `/api/repositories/{id}/snapshots` | Indexed commits kept for the repository; `active` marks the one served |
| `GET` | `/api/meta` | Configured models and retrieval/chunking settings (no URLs or keys) |
| `GET` | `/api/repositories/{id}/files` | Indexed files: path, language, size, line count |
| `GET` | `/api/repositories/{id}/file?path=` | One indexed file's content at the indexed commit |
| `POST` | `/api/chat` `{repository_id, question, history?}` | Grounded answer with citations; up to 10 previous turns for follow-ups |
| `GET` | `/api/repositories/{id}/graph` | Code graph summary: counts, routes, entry points, findings, services, env vars, file imports |
| `GET` | `/api/repositories/{id}/graph/search?q=` | Find definitions and files by name |
| `GET` | `/api/repositories/{id}/impact?target=` | Impact of changing a node (`sym:path#name`, `file:path` or `route:METHOD /path`) |
| `GET` | `/api/repositories/{id}/trace?start=&depth=` | What a node runs, as a tree with evidence |
| `POST` | `/api/repositories/{id}/changes` `{pull_request}` or `{base, head}` | Change-risk report of a pull request or commit range, with a Markdown rendering |
| `GET` | `/api/github-app/status` | Whether the GitHub App is set up, the viewer's linked installations, and what private code may use |
| `GET` | `/api/github-app/register` · `/created` · `/connect` · `/callback` | Browser round trips: create the App from a manifest (admin), link installations |
| `GET` | `/api/github-app/repositories` | Repositories the viewer's installations can read |
| `POST` | `/api/github-app/repositories` `{installation_id, full_name}` | Add (or re-index) a repository read through the App, private ones included |
| `GET` | `/health`, `/health/ready` | Liveness and dependency readiness |

## Configuration

To change or rotate a secret in `.env` (API keys, `GITHUB_CLIENT_SECRET`, `SESSION_SECRET`), run
`scripts/rotate-secret.sh NAME`. It reads the new value with hidden input, or generates one for
`SESSION_SECRET`, writes it without printing it, restarts the API and worker, and checks they are
ready. Delete the old key at the provider afterwards.

See [`backend/.env.example`](backend/.env.example) for every setting and its default. Main
settings:

- `OPENAI_API_KEY` (required unless `OPENAI_BASE_URL` is set), `OPENAI_BASE_URL` (any
  OpenAI-compatible server, such as Ollama), `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS` (required
  for models CodeMind does not know), `EMBEDDING_DOCUMENT_PREFIX` / `EMBEDDING_QUERY_PREFIX`
  (for models trained with task prefixes), `CHAT_MODEL`
- `QDRANT_COLLECTION`: use a separate collection per embedding model, because vectors from
  different models are not comparable. Switching models means re-indexing.
- `CHUNK_LINES`, `CHUNK_OVERLAP`, `CHUNK_MAX_TOKENS`
- Safety limits: `MAX_FILE_BYTES`, `MAX_FILES`, `MAX_CHUNKS`
- Retrieval: `RETRIEVAL_METHOD` (`hybrid`, the default, or `semantic`), `RETRIEVAL_TOP_K`,
  `MIN_RELEVANCE_SCORE` (a floor for vector results; [calibrated](docs/evaluation/threshold.md)
  for `nomic-embed-text`, where no value separates off-topic questions from real ones; recalibrate
  with `python -m app.evaluation.calibrate` after changing the embedding model),
  `ANSWER_CONTEXT_TOKENS` (default 4,500)
  caps the excerpts sent with a question, to stay within free chat tiers' request limits.

## Commit snapshots and incremental indexing

Every index is an immutable snapshot of one commit. A re-index builds a new snapshot beside the one
being served and switches over in a single database commit, so questions keep working while it runs
and a failed re-index leaves the previous snapshot untouched. Files whose path and content hash are
unchanged reuse their chunks and stored vectors instead of being embedded again; re-indexing an
unchanged commit embeds nothing. `SNAPSHOTS_RETAINED` (default 2) ready snapshots are kept per
repository. See [ADR 0004](docs/decisions/0004-commit-snapshots.md).

A repository can be questioned seconds after it is parsed, before its vectors exist. Until
embedding finishes, questions are answered with code-aware keyword search (BM25). The API reports
which method was used (`retrieval`, `retrieval_note`, `search_mode`). A re-index of a fully
embedded repository keeps serving the old snapshot until the new one is complete. See
[ADR 0005](docs/decisions/0005-serve-before-embedding.md).

## Sign-in and quotas

With `GITHUB_CLIENT_ID` set, visitors sign in with GitHub. The OAuth App requests no scopes, and
no GitHub token is stored.

- **Anonymous visitors** get 1 free question (`ANON_FREE_QUESTIONS`) on demo repositories, and
  cannot index.
- **Signed-in users** index their own repositories, which are private to them, and ask up to
  `USER_DAILY_QUESTIONS` (default 4) questions per rolling 24 hours.
- **The owner** (`ADMIN_GITHUB_IDS`) has unlimited questions and manages the demo repositories.
- **Demos are an admin's explicit choice** (`POST /api/repositories/{id}/demo`), never a private
  repository. A repository without an owner (indexed in local mode, before sign-in) is not public.
  Only admins see it, so they can publish or delete it.
- **Conversations** are kept in the browser, separately for each account. Signing out, or another
  account signing in on the same browser, shows none of them. The server stores no question text,
  only a timestamp per question for the limits.
- **Limits are enforced by the API.** A failed answer is not counted.
- **Local mode:** without `GITHUB_CLIENT_ID` everything works as before, with no sign-in and no
  limits.

See [ADR 0006](docs/decisions/0006-identity-and-quotas.md).

## Private and organization repositories

Private repositories are read through a GitHub App that you create for your server. It needs
sign-in and `DATA_ENCRYPTION_KEY` (`scripts/rotate-secret.sh DATA_ENCRYPTION_KEY` generates one).

1. **Create the App.** An admin opens **Settings → Private & organization repositories → Create
   the GitHub App**. GitHub shows the App's permissions and asks you to confirm. It may read code,
   metadata and pull requests, and nothing else. Its secrets are stored encrypted.
2. **Install it** on your account or an organization, and choose the repositories it may read.
   GitHub then sends you back, and CodeMind links the installation to you. It does so only if the
   GitHub account that authorized is the one signed in to CodeMind. An organization's installation
   made by someone else is linked with **Connect** (GitHub confirms you can access it).
3. **Add a repository** from the list. It is visible only to you.

**Private code is never sent to a hosted AI model.** A model server counts as local by its host
name (`LOCAL_MODEL_HOSTS`: localhost, `host.docker.internal`, `ollama` by default).

- With a hosted chat model (for example Groq), questions about private repositories are refused
  before any quota is used.
- With a hosted embedding model, private code is indexed for keyword search only.
- Change Risk, Change Impact, Architecture and the code graph never use a model, and work in full.

**Tokens.** Installation tokens are read-only, created only when needed, kept in memory until
shortly before they expire, and never stored. Clones receive the token through git's environment
configuration, never on the command line, in the URL or in `.git/config`. The clone is deleted
after indexing. See [ADR 0010](docs/decisions/0010-github-app-and-private-code.md).

## Hosting and protection

Anyone with a GitHub account can sign in to a hosted CodeMind. Each user gets the following,
without being an admin:
- their own repositories, public ones by URL;
- private and organization repositories, by installing the server's GitHub App;
- questions (daily quota), Change Risk, Change Impact and Architecture.

Admins (`ADMIN_GITHUB_IDS`) additionally manage the demo repositories and register the GitHub App
once per server.

**How the API protects itself** (details in [ADR 0011](docs/decisions/0011-api-protection.md)):
- **Isolation.** Private repositories are visible only to their owner. Another user, or a visitor
  who isn't signed in, gets 404.
- **Requests from other sites.** POST, PUT, PATCH and DELETE requests sent by a browser on another
  site are refused (the `Origin` check). Session cookies are also `HttpOnly` and `SameSite`.
- **Rate limits** (Redis), per user, or per IP address for visitors. Admins are exempt. An exceeded
  limit returns `429` with `Retry-After`.

  | Limit | Default |
  |---|---|
  | API requests | 300 a minute |
  | Sign-ins | 20 a minute per IP |
  | Questions | 10 a minute |
  | Adding or re-indexing repositories | 20 an hour |
  | Change reports | 30 an hour, one at a time |
  | Repositories per user | 25 |

- **Request bodies** larger than 256 KB are refused.
- **Security headers** on every response: no MIME sniffing, no framing, no referrer, no caching, a
  deny-all content security policy, and HSTS in production.
- **The API port** is published on `127.0.0.1` only. A reverse proxy serves it publicly.

**Deploying.** The production setup (one server, Caddy for HTTPS, embeddings on the server) is
`docker-compose.prod.yml`; see [docs/deployment.md](docs/deployment.md). In general, put the frontend and the API behind an HTTPS reverse proxy (Caddy, nginx or a
platform's load balancer), ideally on one site: `codemind.example.com` plus `api.codemind.example.com`.
Then set:

```env
PUBLIC_API_URL=https://api.codemind.example.com   # https turns on production mode
FRONTEND_URL=https://codemind.example.com
CORS_ORIGINS=["https://codemind.example.com"]
COOKIE_SECURE=true
TRUSTED_PROXIES=["10.0.0.0/8"]                    # your proxy's address(es)
ADMIN_GITHUB_IDS=[123456]                        # your GitHub user id: gh api user --jq .id
```

- **Production mode refuses to start** without secure cookies and an HTTPS frontend, and hides
  `/docs`.
- **The frontend is rebuilt** with `PUBLIC_API_URL`, which is the address the browser calls.
- **Create a new GitHub OAuth App** for the domain, with callback
  `https://api.codemind.example.com/api/auth/github/callback`.
- **Register the GitHub App again** from the hosted site (Settings), so its addresses point at the
  domain.
- **Frontend and API on different sites** (for example two platforms' default domains): set
  `COOKIE_SAMESITE=none`. Prefer a shared site.

AI questions about private repositories need a chat model running on the server itself, because
private code is never sent to a hosted model. Public repositories work with any provider.

## Known limitations

- Private repositories need the GitHub App. Pull request comments and webhooks (analysing each pull
  request automatically) are not built yet. A repository the App loses access to fails on its next
  re-index, with a message saying so.
- Chunks are line windows by default. Chunking by definition (`CHUNKING_STRATEGY=symbol`) and
  adding neighbouring chunks were both measured and found no better. Fusion keeps each method's first
  result, but can still drop a lower-ranked result that only one method found. Questions worded
  unlike the code (for example "never indexed" for a `SKIP_DIRS` list) are missed by every method.
- Citations list every chunk that was retrieved. The answer's inline references are not yet
  verified against them.
- Answer quality is measured on one repository only (25 questions). The CodeMind answer set has
  not been run yet. The labelled sets are small and were labelled by one author.
- Questions that follow a call path across several functions are answered less well: search
  found 42% of the steps on a [call-path set](docs/evaluation/call-paths.md), against 97.5% of
  single-place answers. Calls through typed parameters are not linked yet.
- Each answer is one search followed by one model call. When the first results are incomplete, it
  does not search again; it says what the excerpts do not show.
- Static analysis does not see dynamic dispatch, dependency injection, reflection or code that
  frameworks call by registration. Inherited methods are resolved only through base classes
  defined in the repository. Method calls on values of unknown type are linked only when the
  method name is unique in the repository (marked inferred). A property read without a call is
  not seen as using it. Only Python, JavaScript and TypeScript are analysed. Graph precision and
  recall are measured on two repositories ([results](docs/evaluation/README.md)).
- Change-risk reports read the files outside the change at the indexed commit. When that commit
  is behind the change's base, code added in between is missing from the report; it says so, with
  the number of commits, and re-indexing fixes it. The analysis runs during the request: 10–50
  seconds for 20–150 changed files here, mostly spent fetching files from GitHub. Each analysis
  uses about 4 GitHub API requests (file contents are not counted); without `GITHUB_TOKEN` GitHub
  allows 60 an hour. Risk rules have not been evaluated against labelled pull requests
  yet: they are explained rules, not measured predictions.

## Roadmap

1. **Change risk:** a GitHub App that analyses each pull request and posts the report as a
   comment; analyses in the background and stored for large changes; a labelled set of past pull
   requests (for example ones later reverted or fixed) to measure the risk rules. The analysis
   itself is done (see above).
2. **Code intelligence:** link calls made through typed parameters (`store.search` where
   `store: QdrantVectorStore`), the main gap left on [call-path questions](docs/evaluation/call-paths.md).
   The code graph, hybrid retrieval, change impact and call-path context in chat are done.
   Definition-based chunking was built and measured, and it did not help, so it is off by default
   ([results](docs/evaluation/README.md)).
3. **Agent:** OpenAI tool calling over `search_code`, `read_file`, `find_symbol`, `find_references`
   and `get_dependencies`; citation verification; an "insufficient evidence" fallback; architecture,
   flow tracing, bug analysis and test generation modes.
4. **Evaluation:** retrieval (hit@k, recall@k, MRR) and graph precision and recall are measured
   ([results](docs/evaluation/README.md)), and answers are partly measured
   ([answers](docs/evaluation/answers/README.md)). Next: complete answer runs, a second reviewer
   for the labels, and larger repositories. Only measured results are reported here.
5. **Launch:** authentication and data isolation, rate limits, frontend components, CI, and the
   full stack in Compose.

## License

Copyright (C) 2026 the CodeMind authors. All rights reserved.

CodeMind is proprietary. The source is visible here for review only; it may not be used, copied,
modified, hosted or distributed without written permission. See [LICENSE](LICENSE).
