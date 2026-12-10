# 0008: Hybrid retrieval, and a labelled evaluation before claims

Date: 2026-12-10. Status: accepted.

## Context

Chat used vector search once a snapshot's vectors existed. BM25 keyword search existed, but only
before the vectors were ready or when the embedding provider failed. Embeddings blur exact
identifiers, file names and error strings; keywords miss code described in other words. Neither
method had been measured, so no retrieval claim could be published (the README said so).

## Decision

**Hybrid retrieval.** Once a snapshot's vectors exist, chat runs both searches.

- **Candidates:** each method contributes twice `top_k` candidates; vector candidates must pass
  the relevance threshold.
- **Fusion:** reciprocal rank fusion (RRF, k = 60).
  - We chose RRF over score blending because BM25 and cosine scores are on different scales, and
    BM25 scores are not comparable across questions.
  - A fused chunk keeps its cosine score and its matched terms, so the context panel shows both.
- **Kept behaviour:**
  - The "nothing relevant, so don't ask the model" path stays. When vector search finds nothing
    above the threshold, keyword hits count only if they match an identifier written as code or
    at least two different words.
  - Keyword-only search still serves before vectors exist and when embedding fails.
  - `RETRIEVAL_METHOD=semantic` restores vectors only.

**An evaluation harness** (`app/evaluation`) measures retrieval and the code graph against
hand-labelled datasets pinned to a commit.

- It refuses to run against any other commit.
- It measures what chat would send (same k and token budget), so methods are compared on equal
  terms.
- It uses no chat model, so it can run often at no cost.
- Results are committed under `docs/evaluation/results/`, and only those numbers are quoted.

## Results that informed this decision

Full tables, per-question failures and caveats are in
[docs/evaluation](../evaluation/README.md).

- **Hybrid beat vector-only search** on both evaluated repositories, both in answers found and in
  rank of the first relevant excerpt. That justifies the new default.
- **Keyword search alone found 1–2 more answers than hybrid** on both repositories. In two cases
  one method ranked the answer first and plain RRF still dropped it.
  - Weighted fusion or a guaranteed place for each method's top hit are the candidate fixes.
  - They are deliberately not tuned on the same 37 questions. They need new questions to be
    measured fairly.

## Consequences

- Each question costs one embedding call and two searches, as before, plus a BM25 lookup on an
  index that is cached per snapshot.
- The labelled sets are small (37 questions and 30 graph targets) and labelled by one author. The
  numbers support the direction of these decisions, not small differences between methods.

## Amendment (day 3): keep each method's first result

The evaluation showed plain RRF dropping a result that one method had ranked first: a chunk
found by both methods at moderate ranks scores 2/(60+r), which beats 1/61.

- **Change:** each method's top result now keeps a place, replacing the lowest-ranked fused
  result.
- **Measurement:** 22 held-out questions were labelled and committed before the change, and this
  was the only variant measured.
  - It changed none of the 22 held-out results.
  - It recovered the two original failures without losing anything elsewhere.
- **Decision:** kept, as a fix for a documented failure rather than a general accuracy gain.
- **Held-out results:** hybrid found 12 of 15 new CodeMind questions, against 10 for keyword and
  11 for vectors, which supports hybrid as the default.

