# 0007: A code graph from static analysis, stored per snapshot

Date: 2026-12-10. Status: accepted.

## Context

Retrieval finds text that resembles a question. Engineers also ask questions that text
similarity cannot answer reliably:

- What breaks if I change this?
- What does this endpoint run?
- Which tests cover it?
- Is it used at all?

Those answers are structural. They need to know which definition calls, imports, renders or
handles which, across the frontend and backend. A language model asked to infer that from a few
excerpts guesses. The answers had to come from parsed code, cite a file and line, and say how sure
they are.

## Decision

### Extraction: per-file facts

- **Python** is parsed with the standard `ast` module.
- **JavaScript and TypeScript** are parsed with Tree-sitter.

Each file produces `FileFacts`:

- definitions, with their decorators;
- imports and calls;
- JSX renders;
- HTTP routes (FastAPI, Flask, Express, Next.js) and HTTP requests (fetch, axios, httpx, requests,
  API wrappers and test clients);
- ORM models and their relations;
- environment-variable reads, and entry points.

Facts depend only on the file's own text, so they are computed once per file version.

### Linking: one graph per snapshot

`build_graph` resolves the facts across files:

- import paths, using Python packages and tsconfig/jsconfig path aliases;
- calls, through those imports;
- method calls on `self`, `this` and `cls`, through the class and then its base classes defined in
  the repository (depth-first, in declaration order); `super().m` / `super.m` start at the bases;
- requests, matched to routes by method and URL pattern.

Functions inside a named object literal (`const api = { ask: () => ..., meta() {} }`) are methods
of that object (`api.ask`), so `api.ask(...)` elsewhere links to the exact function rather than to
the file. Objects without functions stay data.

The result has typed nodes: `file:`, `sym:path#qualname`, `route:METHOD path`, `ext:` and
`env:`. Edges are typed, and each carries its evidence (path and line).

Every edge is either **confirmed** or **inferred**:

- **Confirmed:** resolved by the language's rules (an import, a call through an imported name, a
  decorator route).
- **Inferred:** matched heuristically. Examples: a request URL matched to a route, or a method
  call matched to the only method with that name.

A query result takes the weakest confidence on its path.

### Persistence

- **Facts on the file.** `source_files.facts` holds the facts JSON, and `facts_version` holds the
  analyzer version.
  - Re-indexing reuses the facts of any file whose path and SHA-256 are unchanged and whose
    version matches `ANALYZER_VERSION`. Only changed files are parsed again.
  - Bumping the version (for example `facts-v2`, which added decorators and test-client requests)
    re-parses everything on the next index or the next graph build.
- **The graph per snapshot.** `snapshot_graphs` holds one row per snapshot: the linked graph as
  JSON, counts and build time.
  - It is written in the indexing job, after the files are saved.
  - A failure there is logged and never fails indexing: search and chat do not depend on it.
  - Snapshots indexed before this change get their graph built on first use.
- **In memory.** An LRU of eight `GraphIndex` objects (adjacency lists) per API process. Queries
  are breadth-first searches over them.

### Queries

Each query has a definition precise enough to test against a hand-checked answer key
(`tests/fixtures/farmshop_expected.json`):

- **Impact of a definition, file or route.** For a route, the result is its callers and the
  tests that request it.
  - *What depends on it:* breadth-first search over incoming calls, references, renders, inherits
    and uses_model (plus imports for a file), up to three steps, excluding test code.
  - *Routes:* routes whose handler is affected.
  - *Frontend callers:* frontend code requesting those routes (inferred).
  - *Tests:* tests that call the target or an affected definition, or request an affected route
    (inferred).
  - *Untested callers:* direct callers that no test reaches.
- **Trace.** Calls, renders, HTTP requests and their handlers, models, services and settings,
  followed in source order to depth 8. Each node is shown once; later occurrences are marked as
  repeats.
- **Assessments.**
  - *Import cycles:* Tarjan's algorithm on file imports.
  - *Possibly unused:* top-level definitions nothing refers to, excluding tests, entry files, route
    handlers, decorated functions (possibly registered with a framework) and migrations.
  - *Called but untested:* functions that non-test code calls and no test reaches. A test reaches
    code by calling it, by requesting the route that runs it, by importing a module whose
    top-level code calls it, or through what any of those call, render or contain.
  - *Requests to missing routes.*

### Chat

A question that names a definition in code form gets three things from the graph:

- the definition's chunk;
- up to three call-site chunks;
- one-line facts with file:line: callers, the route it handles, tests that call it or that none
  do.

Plain words never match. Graph chunks use at most 60% of the excerpt token budget.

## Alternatives considered

- **A graph database (Neo4j and similar).** Another service to run, back up and keep consistent
  with Postgres. The graphs are small: CodeMind itself has 475 definitions and 1,364 edges, about
  400 KB of JSON. Queries are bounded-depth searches that take milliseconds in memory.
- **Node and edge tables in Postgres.** These allow SQL over edges across snapshots, but turn
  every query into recursive CTEs, and saving a graph becomes a bulk insert of thousands of rows.
  If cross-snapshot queries are needed (diffing two commits' graphs), this is the migration path,
  and the JSON can be loaded into tables.
- **Language servers, SCIP or LSIF indexers.** These are more precise for calls inside one
  language. They need a full build environment per repository: installed dependencies, a
  compiler, a resolved virtualenv. Cloning arbitrary public repositories cannot provide that
  safely. They also do not link a frontend request to the backend route that serves it.
- **Asking the language model.** It produces plausible but unverifiable relationships. Rejected,
  because every relationship must cite where it was found.

## Consequences

- Structural answers are reproducible and cite evidence. The same commit always gives the same
  graph.
- Static analysis cannot see dynamic dispatch, dependency injection, reflection, string-built
  imports or framework registration. Inherited methods resolve only through base classes defined
  in the repository. Other untyped method calls resolve only when the name is unique (inferred). The UI states these limits next to the results, and "possibly unused" says to check
  before deleting.
- Only Python, JavaScript and TypeScript are analysed. Other files still get search and chat.
- On CodeMind's own index (commit `02fb288`):
  - 92 of 110 files analysed;
  - graph linking took 27 ms during indexing;
  - the first summary request after an API restart took 0.30 s, and 0.015 s after that;
  - impact and trace requests took under 10 ms.

  These are single measurements on a laptop, not benchmarks.
