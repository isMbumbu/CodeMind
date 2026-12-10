# ADR 0005: Serve a snapshot before its vectors exist, with keyword search

Status: accepted (2026-12-10)

## Context

On hosted free tiers, embedding dominates indexing time. Gemini's free tier allows 30,000
embedding tokens per minute, confirmed by the provider's own 429 response. Two measured runs:

- `ismbumbu/codemind`: 110 files and 210 chunks took 342 s. Cloning and parsing took about 5 s
  of that.
- `pallets/itsdangerous`: 67 chunks took about 70 s.

Before this change, a repository could not be used at all until every chunk had a vector. A new
user was looking at "0 of 210 chunks" for minutes. Paying for a higher quota shortens the wait,
but does not remove it for large repositories.

## Decision

1. **Serve early.** Once a snapshot's files and chunks are committed, an index job activates it
   immediately if no fully embedded snapshot is being served. This covers a first index, or a
   repository whose previous embedding never finished. `Snapshot.embedded_at` stays null until
   every vector is stored.
2. **Never downgrade.** If the snapshot being served is fully embedded, it keeps serving until the
   new snapshot is complete. A re-index therefore never makes answers worse while it runs. This is
   the switch-over rule from ADR 0004.
3. **Keyword retrieval.** In-process BM25 over the served snapshot's chunks, with each chunk's
   path included in the text it indexes.
   - Tokenization is code-aware. Each identifier is kept whole and split into its camelCase and
     snake_case parts. Light suffix folding means "signatures" and "verified" match "signature"
     and "verify". Question words are stopwords.
   - Indexes are cached per snapshot id (LRU). A snapshot's chunks never change, so a cached
     index never goes stale.
4. **Retrieval choice** lives in `retrieval.search.retrieve`:
   - semantic search when `embedded_at` is set;
   - keyword search otherwise;
   - keyword search also when the question itself cannot be embedded (for example, while an index
     job is using the shared quota).

   Indexing waits out rate limits; questions never do.
5. **Honesty in the API.**
   - `ChatResponse.retrieval` reports which method found the excerpts, and `retrieval_note` says
     why keyword search was used.
   - Keyword citations have `score: null` plus the `matched_terms`. BM25 scores are not comparable
     across questions, so they are not shown as a relevance figure.
   - `RepositoryOut.search_mode` is `none`, `keyword` or `semantic`.
6. **Embedding failure no longer makes the repository unusable.** If embedding fails, the job is
   reported as failed, but the early-served snapshot keeps answering with keyword search. A
   re-index finishes the vectors. It is not treated as "up to date", because `embedded_at` is
   null, and vectors already stored are reused.

## Why not PostgreSQL full-text search

- PostgreSQL's stemmers and parsers are built for natural language. They would not split
  `getUserName` or `get_user_name` into the parts people search for.
- The test suite runs on SQLite.
- A snapshot's chunks never change, so a per-snapshot index built once in memory is simple and
  valid until the snapshot is deleted. At the 25,000-chunk limit it fits comfortably in an API
  process.

## Measured result

Live, on the Gemini free tier, with `pallets/itsdangerous` (67 chunks):

| | Before | After |
|---|---|---|
| First answerable question | about 70 s | 3.6 s, keyword search |
| Fully semantic | about 70 s | about 70 s, continuing in the background |

The keyword answer cited the same top chunk as the later semantic answer
(`src/itsdangerous/signer.py:211-266`). This is one question on one repository, not an
evaluation. Retrieval quality will be measured with the labelled evaluation set.

## Not done here

**Hybrid fusion (BM25 plus vectors, combined by rank) once vectors exist.** It is likely to help
identifier-heavy questions. It will be enabled only after the evaluation set shows that it does,
not before.
