# Day 2 report: code intelligence

Date: 2026-12-10. Branch: `intelligence`, based on `day2`.

## Goal

Give answers that text search cannot: what a change affects, what a request runs, which tests
cover what, and what looks unused. Each answer comes from parsed code, cites the file and line it
was found at, and says how certain it is. The design is in
[ADR 0007](../decisions/0007-code-graph.md).

## What was built

| Area | Delivered |
|---|---|
| Extraction | Python (`ast`) and JS/TS (Tree-sitter) facts per file: definitions with decorators, imports, calls, JSX renders, routes (FastAPI, Flask, Express, Next.js), HTTP requests (fetch, axios, httpx, requests, API wrappers, test clients), ORM models and relations, env reads, entry points |
| Linking | One graph per commit. Python packages (including namespace packages without `__init__.py`), tsconfig aliases, frontend requests matched to backend routes. Every edge is confirmed or inferred, and cites a path and line |
| Persistence | Facts stored on each file and reused when the content and analyzer version are unchanged; graph stored per snapshot; LRU of in-memory indexes; graphs for older snapshots built on first use |
| API | `/graph`, `/graph/search`, `/impact`, `/trace` |
| UI | Change Impact (search, dependents by distance, routes, frontend callers, tests, untested callers, settings and services touched); flow trace tree; Architecture routes table, package dependencies and assessments, scoped per module; findings open Change Impact |
| Chat | Definitions named in code form bring their code, call sites and graph facts into the answer; excerpts capped by a token budget |
| Tests | Backend 203 passing (graph queries checked against a hand-made answer key for the `farmshop` fixture, plus API and chat tests); frontend 149 passing. ruff, mypy, ESLint and tsc clean |

Commits: `3d0bfb2`, `e42e25e`, `f4a6c9e`, `6d6fffb`, `dc17228`, `2eb45f4`.

## Demo: CodeMind analysing itself

Everything below comes from the running stack, using CodeMind's own index at commit `02fb288`.
Nothing was edited.

### Summary (`GET /api/repositories/{id}/graph`)

- 92 of 110 files analysed. The rest are Markdown, YAML, JSON and other files.
- 475 definitions and 1,240 relationships (52 inferred), including:
  - 395 calls, 231 file imports and 206 references;
  - 67 JSX renders and 54 model uses;
  - 38 HTTP requests matched to routes, and 75 test links.
- 13 API routes:
  - 10 requested by frontend code;
  - 12 requested by a test. The exception is `/health/ready`; `git grep` confirms no test requests
    it.
- External services: celery, httpx, openai, qdrant_client, redis, tiktoken. 30 environment
  variables.
- Assessments: no import cycles, 24 functions called but untested, and 1 possibly unused
  definition (`citationAnchorId` in `frontend/lib/citations.ts`). `git grep` shows that last one is
  referenced nowhere.

### Flow trace: `POST /api/chat`

```text
POST /api/chat
  chat                     handles      chat.py:28
    Repository             uses model   chat.py:37
    semantic_search        calls        chat.py:43
      Chunk                uses model   search.py:41
      RetrievedChunk       calls        search.py:52
    answer_question        calls        chat.py:53
      Answer               calls        service.py:37
      format_context       calls        service.py:42
    ChatResponse           calls        chat.py:56
    Citation               calls        chat.py:60
    permalink              calls        chat.py:66
```

All steps are confirmed. This is the code at `02fb288`; `semantic_search` has since been replaced.

### Change impact: `get_settings` (`backend/app/core/config.py`)

- 24 dependents: 14 direct, 7 at two steps, 3 at three steps.
- 4 routes reach it: `DELETE /api/repositories/{id}`, `GET /api/meta`, `GET /health/ready` and
  `POST /api/chat`.
- One frontend file requests those routes.
- Tests: `conftest.py`, `test_api.py` and `test_worker.py`.
- One direct caller no test reaches: `readiness`. That is correct, because no test requests
  `/health/ready`.

### Graph-aware chat

Question: "What calls `answer_question` and what would break if I changed its signature?"

- Before this change, that question depended on search happening to retrieve the call site.
- Now the definition (`service.py`) and the call site (`chat.py:53`) are added from the graph, and
  the answer cites both. It correctly says the chat route is the only caller.
- In the response, the two graph excerpts carry `matched_terms: ["answer_question"]`.

### Timing

Single measurements on a laptop, so indicative only:

- graph linking for CodeMind took 27 ms during indexing;
- the first summary request after an API restart took 0.30 s (loading about 400 KB of JSON), and
  0.015 s after that;
- impact and trace requests took under 10 ms.

## Accuracy work: false positives found on real code

The first run on CodeMind reported 7 "possibly unused" and 61 "untested" definitions. I read each
one. Most were caused by four systematic gaps, each fixed in the analysis rather than filtered
out:

1. **API tests were invisible.** `client.post("/api/...")` is now a test request, matched to
   routes (inferred).
2. **Framework-registered functions** (Celery signal handlers) are recorded as decorated and not
   called unused.
3. **Migrations** (`upgrade` and `downgrade`) are run by tooling, so they are excluded.
4. **Reach was too narrow.** Nested functions are now reached through their parent. Module-level
   code run when a test imports it is now reached. `conftest.py` and vitest/jest setup files now
   count as tests.

Result: 1 possibly unused (a genuine finding) and 24 untested. I spot-checked samples of the 24
(`jobLabel`, `relativeTime`, `readiness`) against the test suites and found no tests for them.
I have not checked all 24 by hand.

## Known limitations

- **Object-literal API clients are coarse.** Methods of `export const api = { graph: (id) =>
  request(...) }` are not definitions in the graph, so their calls are attributed to the file.
  Impact on `request` in `frontend/lib/api.ts` therefore lists every file that imports `api.ts`
  (23 dependents) instead of the specific callers.
  - Fix: treat object-literal methods as definitions (`api.graph`) and resolve `api.graph(...)`
    calls on imported objects.
- **Method calls on values of unknown type** are linked only when the method name is unique in
  the repository (inferred). Otherwise they are dropped, which under-reports dependents.
- **Dynamic behaviour** (dependency injection, reflection, registries, string-built imports) is
  not visible. The UI says so next to every result, and "possibly unused" says to check before
  deleting.
- **Graph precision and recall are now measured** on two real repositories (30 targets): 92–100%
  precision and 90–92% recall. Misses came from inherited methods, `super()` calls and
  object-literal methods; all three were fixed on day 3 (itsdangerous recall 0.90 → 1.00). See
  [the evaluation](../evaluation/README.md).
- **Graphs are not compared across commits yet.** Impact of a diff or pull request needs a graph
  diff between two snapshots. Both graphs are already stored.

## Next steps

1. Object-literal methods as definitions (the coarse impact above).
2. Pull-request impact: diff two snapshots' graphs, then run impact on the changed definitions.
3. Symbol-aware chunking using the extracted definitions, so search excerpts align with functions.
4. Done the same day: [evaluation](../evaluation/README.md) of retrieval methods, graph context and
   graph precision and recall, plus hybrid retrieval ([ADR 0008](../decisions/0008-hybrid-retrieval-and-evaluation.md)).
