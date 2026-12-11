# Call paths: following the code graph in chat

Run: 2026-12-11. Raw results: `results/2026-12-11-codemind-flow-{before,path-steps}.json`.

## The problem, measured

The retrieval sets mostly ask about one place in the code, and hybrid search finds 97.5% of
those (CodeMind main set). Questions that follow a path through several functions ("which
functions run between the chat endpoint and the model?") were not measured. A new set,
[`codemind-flow.json`](../../backend/app/evaluation/datasets/codemind-flow.json), was written and
labelled before this change and before any method was run on it. It has 8 questions on CodeMind
@ `02fb288`, with every step of each path labelled, so recall is the share of the path found.

Before the change, hybrid search with the graph found **36.7%** of the steps (hybrid alone:
28.5%). That confirms the weakness: search finds code that resembles the question, not the code
that the code calls.

## The change

When a question names a definition, graph-aware chat already added its code and its callers.
It now also adds the definitions on its call path (`path_steps` in
`backend/app/retrieval/graph_context.py`), using the existing flow trace:

- **What is followed:** calls and component renders, and frontend requests through to the route
  handler that serves them. Classes and components are followed through the methods they contain.
- **What is skipped:** calls that only construct a class (models, enums, errors), tests, and
  nodes without code.
- **Order:** nearest steps first; at the same distance, larger definitions first. The work is
  usually done in `_build_snapshot`, not in `utcnow`. Line order without skipping constructors was tried first. It picked
  constructors and two-line helpers, and found 39.8%.
- **Limit:** at most 3 steps per named definition, within the graph's existing share of the
  excerpt budget.
- **Facts:** the facts sent to the model now include "Its call path continues to: …" with the
  file and line of each step.

## Result

| Set | Before | After |
|---|---|---|
| Call paths (8): recall, hybrid + graph | 0.367 | **0.423** |
| CodeMind main (20): recall / MRR | 0.975 / 0.780 | 0.975 / 0.780 |
| CodeMind held-out (15): recall / MRR | 0.800 / 0.585 | 0.800 / 0.585 |
| itsdangerous (17): recall / MRR | 0.853 / 0.765 | 0.853 / 0.765 |
| itsdangerous held-out (7): recall / MRR | 1.000 / 0.857 | 1.000 / 0.857 |

The two questions that improved name a definition: f05 (`run_index_job`, 0.2 → 0.4) and f07
(`api.ask`, 0.75 → 1.0, now reaching the backend handler through the route). Questions written
in plain words (f02, f04, f06, f08) are unchanged, because the graph is only used when the
question names a definition. No other set changed.

## What still blocks call paths

- **Calls through typed parameters are not linked.** In `semantic_search(store: QdrantVectorStore,
  embedder: Embedder, ...)`, the calls `store.search` and `embedder.embed` produce no edge. The
  analyzer resolves `x.method()` only for `self`, imports, or a method name that is unique in the
  repository. This blocks f01, f03 and f04. Resolving parameter annotations is the next change.
  It needs the analyzer version bumped and the dataset repository re-indexed at its commit.
- **Plain-language questions get no graph help.** Starting the path from the top search results
  instead of from names in the question would cover them. It has to be measured against the
  single-place sets, where extra context displaces hits (see the neighbouring-chunk experiment).
- **Framework dispatch is invisible.** `index_repository.delay(...)` (Celery) is not a call that
  static analysis can follow to the worker.

## Limits

8 questions, labelled by the AI assistant that wrote the change, on one repository. The set was
committed before the change was measured (commit `ba59fe2`). One question moves recall by up to
12 points.
