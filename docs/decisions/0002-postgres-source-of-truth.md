# ADR 0002: PostgreSQL is the source of truth; Qdrant is a derived index

**Status:** accepted (2026-12-09)

## Context
The original implementation kept chunk text only in Qdrant payloads and threw the clone away.
Nothing could re-read a file, verify a cited line range, or rebuild the index without re-cloning.

## Decision
Each indexing job stores `source_files` (full content and SHA-256 at the indexed `commit_sha`) and
`chunks` (path, 1-indexed line range, token count, text) in PostgreSQL. Qdrant points share the
chunk's UUID and carry only routing metadata (`repository_id`, path, lines). Search results are
always hydrated from PostgreSQL, and a vector without a backing row is never cited.

## Consequences
- Tools can read exact file contents at the indexed commit, and citations become GitHub
  permalinks (`/blob/<sha>/<path>#L<a>-L<b>`).
- PostgreSQL full-text search and the symbol graph can be added to the same tables.
- Storage roughly doubles for source text, which is acceptable at the configured repository limits.
