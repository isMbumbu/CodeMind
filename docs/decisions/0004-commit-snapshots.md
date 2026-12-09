# 0004: Commit snapshots and incremental re-indexing

Date: 2026-12-10. Status: accepted.

## Context

Indexing replaced a repository's files, chunks and vectors in place. During a re-index the
repository could not be queried, a failure after the old index was cleared left nothing usable,
and every re-index re-embedded every chunk. The roadmap also needs several commits side by side
(diff and pull-request impact analysis) and every row scoped to a commit.

## Decision

- A `snapshots` table: one row per indexed commit. `source_files` and `chunks` belong to a
  snapshot. `repositories.active_snapshot_id` names the snapshot every request reads.
- A job builds a new snapshot in the `building` state and makes it active in one commit. Jobs
  never modify the active snapshot. A failed or interrupted job's snapshot is deleted with its
  vectors.
- Qdrant points carry `snapshot_id`; searches filter on repository **and** snapshot, so half-built
  and old snapshots are never visible. Postgres hydration filters the same way.
- Reuse: a file with the same path and SHA-256 as in the active snapshot copies its chunk rows and
  its stored vectors (read back from Qdrant) into the new snapshot. Reuse happens only when the
  *index signature* matches: a hash of the chunker version, chunking settings, ingestion limits,
  embedding model and dimension, document prefix and collection. A vector missing from Qdrant is
  embedded again rather than skipped.
- Same commit and same signature: the job finishes immediately and points at the active snapshot.
- Retention: the newest `SNAPSHOTS_RETAINED` ready snapshots are kept (the active one always);
  older ones are deleted, vectors first.
- Migration 0002 carries each existing index over as a ready snapshot with an empty signature
  (never reused, as its settings are unknown). The worker tags pre-existing vectors with their
  snapshot id at start-up.

## Consequences

- Questions keep working during re-indexing and after a failed re-index.
- Re-indexing a commit with few changes embeds only the changed files.
- Storage grows with retention (two snapshots by default). Chunk rows are copied rather than
  shared between snapshots, which keeps deletion simple at the cost of duplicate text.
- Every later table (symbols, edges, analysis results) is keyed by snapshot.
