# ADR 0009: Change-risk analysis of pull requests

- Status: accepted
- Date: 2026-12-10

## Context

Change Impact ([ADR 0007](0007-code-graph.md)) answers "what depends on this definition?" for code
that is already indexed. A team reviewing a pull request needs that answer for every definition the
pull request touches, including ones it adds or removes, with any test gaps, and with what might
break. That answer must hold for the pull request's version of the code, not the indexed one.

## Decision

**Two graphs per change.**

- The repository outside the change comes from the indexed snapshot's stored facts.
- The changed files are fetched from GitHub at the change's merge base and head, analysed with the
  same extractors, and overlaid on those facts.
- `build_graph` then builds a *before* graph and an *after* graph. No re-indexing and no embeddings
  are needed.
- Files CodeMind does not analyse (documentation, styles, data) are listed but not fetched.

**Changed definitions from the diff.**

- Each patch hunk's removed lines are attributed to the innermost definition containing them in the
  base version, and its added lines to the innermost definition in the head version.
- By name: only in head means added, only in base means removed, and both means modified.
- A signature change compares the two versions' signatures.
- When GitHub sends no patch (very large or binary diffs), each definition's own text is compared
  instead, excluding nested definitions. The tests check that both methods agree.

**Queries reused, not re-implemented.**

- `impact()` on the after graph gives dependents, routes, frontend callers and tests for added and
  modified definitions; on the before graph it does the same for removed ones.
- `reached_by_tests()` decides coverage.

**Risk rules, not predictions.** Every rule cites the lines it rests on. A report's level is the
highest rule that matched; "no rule matched" is said as such, never as "safe".

| Level | Rule |
|---|---|
| High | A removed definition is still used by files the change does not touch |
| High | A moved file is still imported by its old path from untouched files |
| High | A removed route is still requested by untouched frontend code |
| High | A request added or changed by the change matches no route |
| Medium | A signature changed and callers in untouched files were not updated |
| Medium | Changed code that other code or a route depends on is reached by no test |
| Medium | A changed definition has 15 or more dependents (an uncalibrated heuristic) |
| Medium | A database migration changed |
| Low | Changed code with no dependents is reached by no test |
| Low | New environment variables are read; dependency manifests changed; a changed file did not parse |

**Report shape.**

- One JSON report, which the UI renders.
- The same report rendered as Markdown for a pull-request comment:
  - lines in changed files link to the change's commits;
  - other lines link to the indexed commit they were read at.
- Results are cached in-process per (snapshot, base, head, analyzer version).

**GitHub access.**

- REST API: the pull request, the comparison (for the merge base) and the file list, which includes
  patches.
- File contents come from `raw.githubusercontent.com`, which does not count against the API rate
  limit.
- `GITHUB_TOKEN` is optional and only raises GitHub's limit.
- Failed connections are retried; answered requests are not.

## Alternatives considered

- **Index the head commit.** This is exact, but costs a full indexing run and embeddings per pull
  request. Most of the repository is unchanged, so the overlay reuses it.
- **Clone in the worker and diff locally.** This has no rate limit, and is the likely next step for
  very large changes and for a GitHub App. It needs analyses to run as stored background jobs. The
  synchronous version answered real pull requests of 20–150 files in 10–50 seconds.
- **Have a language model write the risk assessment.** This was rejected as the source of findings,
  because they would not be reproducible or traceable to evidence. A model-written summary may come
  later, but only over this report and citing only its evidence.

## Consequences

- **The indexed commit can differ from the change's base.** The report then says by how many
  commits, and that code added in between is missing. Re-indexing removes the gap.
- **The analyzer's blind spots carry over:** dynamic dispatch, dependency injection, framework
  registration, and property access without a call.
- **The risk rules are not yet measured.** The next step is a labelled set of past pull requests
  (reverted, hot-fixed, or known to have broken something), labelled before the rules run on them.

**Building this exposed two analyzer bugs, both fixed (analyzer `facts-v4`).**

- **Test requests through other client names.** Tests that request routes through a test client
  not named `client` (for example `browser.post("/logout")`) were not linked to the route.
- **Imports resolved to a test fixture.** In CodeMind itself, `from app.main import app` in the
  tests resolved to a test fixture's own `app` package, because the resolver preferred the longest
  shared path. Imports now resolve under the source root that contains the importing file, as Python
  does.

The graph evaluation is unchanged by both fixes (itsdangerous 20/20, CodeMind 22/24).
