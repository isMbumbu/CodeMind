# Calibrating `MIN_RELEVANCE_SCORE`

Run: 2026-12-11. Embedding model `nomic-embed-text` (Ollama). Raw results:
[`results/2026-12-11-threshold-calibration.json`](results/2026-12-11-threshold-calibration.json).
Tool: `python -m app.evaluation.calibrate` (no chat model is called).

## Question

Vector results scoring below the cut-off are dropped. Is there a value that keeps the code that
answers real questions and drops everything for questions unrelated to the code? If there were,
those questions could be answered "off-topic" without a 6K-token model call.

## Method

Every question in the four datasets was searched with no cut-off. For each question, the top 16
chunks (the hybrid candidate pool) were kept with their cosine scores, and each chunk was marked
relevant if it overlaps a labelled answer.

| Kind | Questions | Source |
|---|---|---|
| Answerable | 59 (24 itsdangerous, 35 CodeMind) | the retrieval datasets, labelled with answer lines |
| Unanswerable | 16 (8 per repository) | on-topic questions about features the repository does not have |
| Off-topic | 10 per repository | [`offtopic.json`](../../backend/app/evaluation/offtopic.json), written before scoring |

## Result

Best score per question (min / median / max):

| | itsdangerous | CodeMind |
|---|---|---|
| Answerable | 0.53 / 0.69 / 0.77 | 0.61 / 0.68 / 0.77 |
| Unanswerable | 0.61 / 0.69 / 0.73 | 0.58 / 0.63 / 0.67 |
| Off-topic | 0.43 / 0.53 / 0.65 | 0.46 / 0.52 / 0.69 |

The ranges overlap. "Tell me a joke about Python." scores 0.65 and 0.69, higher than the weakest
real questions. No cut-off separates the two on either repository.

| Cut-off | Relevant chunks kept (of 79) | Answerable with a relevant chunk (of 59) | Off-topic with any chunk (of 20) |
|---|---|---|---|
| 0.25 (current) | 79 | 53 | 20 |
| 0.45 | 79 | 53 | 19 |
| 0.50 | 78 | 52 | 14 |
| 0.55 | 76 | 51 | 6 |
| 0.60 | 68 | 48 | 2 |

The 6 answerable questions without a relevant chunk at 0.25 are retrieval misses at any cut-off;
they are discussed in the [retrieval results](README.md). Unanswerable questions behave like
answerable ones: all 16 keep chunks up to 0.55. They are on topic, so the code they retrieve is
related, and it is the model that must say the feature is missing.

## Decision

- **The cut-off stays at 0.25.** It is a floor against unrelated vectors, not an off-topic filter.
  Up to 0.45 it changes nothing measured. Above that, every gain against off-topic questions costs
  relevant code. At 0.55 it would stop 14 of 20 off-topic questions, but lose 3 of 79 relevant
  chunks and leave 2 more real questions without their answer.
- **Off-topic questions are handled by the model**, as before: the prompt has a fixed off-topic
  reply, which the API returns without citations. This costs a model call per off-topic question.
  The score cannot avoid that call without refusing real questions.
- These numbers are specific to the embedding model. Cosine scores from another model are on a
  different scale, so changing `EMBEDDING_MODEL` means running the calibration again.

## Limits

- Two repositories, 59 answerable questions, and 10 off-topic questions written by one author (the
  AI assistant). "Off-topic" here means clearly unrelated; borderline questions (general
  programming questions asked in a repository) were not tested.
- The cut-off applies to vector results only. Keyword results have no comparable score. In hybrid
  mode, an off-topic question can still bring keyword matches. When vector search returns nothing,
  `fuse` keeps a keyword match only if it matches a code identifier or two different words.
