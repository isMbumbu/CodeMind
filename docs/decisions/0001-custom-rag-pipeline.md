# ADR 0001: A custom retrieval pipeline instead of LlamaIndex

**Status:** accepted (2026-12-09)

## Context
CodeMind's retrieval has to be code-specific: symbol-bounded chunks, a symbol and import graph,
hybrid keyword and vector search, and citations that point at exact line ranges and can be verified
after generation. The starter code was already a small custom implementation.

## Decision
Build the pipeline from small, explicit modules (`ingestion`, `embeddings`, `vectorstore`,
`retrieval`, `answering`). Each external service sits behind a protocol: `Embedder`, `ChatModel`,
`RepositoryFetcher` and `JobDispatcher`.

## Consequences
- Every step can be inspected and tested offline with deterministic fakes. The test suite needs
  no network access and no API key.
- Chunk identity, line ranges and payloads are under our control, which citation verification
  depends on.
- We write some plumbing that a framework would provide (batching, retries via the OpenAI client).
