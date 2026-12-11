# Evaluation: retrieval and the code graph

First run: 2026-12-10. Raw results are in [`results/`](results/). The datasets are in
[`backend/app/evaluation/datasets/`](../../backend/app/evaluation/datasets/).

These numbers come from small, hand-labelled sets: 37 retrieval questions and 30 graph targets
across two repositories. One question moves a repository's hit rate by 5–6 points. Read
differences of that size as ties.

## Update (day 4): chunking by definition and neighbouring chunks did not help

**Change tested:** `symbol_chunks` (`backend/app/ingestion/chunking.py`) cuts analysed files only
between definitions. A function or class that fits the budget (80 lines, 1,200 tokens) is never
split, small neighbours merge, a large class splits between its methods, and only a single
oversized definition falls back to windows. It is enabled with `CHUNKING_STRATEGY=symbol`.

**Method:** CodeMind was indexed at the datasets' commit (`02fb288`) once with each strategy,
using `python -m app.evaluation.reindex`. Both sets were run against each index. Re-indexing with
windows reproduced the earlier baseline exactly (hybrid recall 0.975, MRR 0.711).

| Hybrid retrieval (what chat uses) | Windows | Definitions |
|---|---|---|
| Main set (20): recall | 0.975 | 0.925 |
| Main set: MRR | 0.711 | 0.708 |
| Main set: MRR with graph | 0.780 | 0.802 |
| Held-out (15): hit = recall | 0.800 | 0.733 |
| Held-out: MRR | 0.585 | 0.547 |

**Why it lost:** tighter chunks are more precise, but an 80-line window sometimes spans two
labelled places that are near each other. In c01, `fetch.py:1-80` covered both the clone
settings (30–46) and the start of `GitCloneFetcher` (57–101). With definition chunks, the class
became its own chunk and fell outside the top 8. The held-out set shows the same direction, with
one more question missed.

**Decision:** windows stay the default (`CHUNKING_STRATEGY=window`). The window index signature is
unchanged, so existing snapshots are reused. Definition chunks remain available for repositories
of mostly large functions. This was measured on one repository, by the author, with small sets
(20 + 15). It is a reason not to switch, not proof that definition chunking is worse in general.

Results: `results/2026-12-11-codemind{,-heldout}-{window,symbol}-chunks.json`.

### Neighbouring chunks: also no gain, not built

The obvious follow-up was to send, with each top hit, the chunk next to it in the same file. It
was measured on window chunks before writing any product code, with a throwaway script that
reorders the hybrid results and then applies the same excerpt limit (8) and token budget (4,500)
as chat. The budget is the constraint: answers already use about 4,000 of the 4,500 tokens
(mean 4,042 on the main set, 3,808 held-out), so every neighbour displaces a lower-ranked hit.

| Variant (hybrid + graph) | Main recall | Main MRR | Held-out hit | Held-out MRR |
|---|---|---|---|---|
| None (current) | 0.975 | 0.780 | 0.800 | 0.585 |
| Next chunk of top 1 | 0.975 | 0.780 | 0.800 | 0.585 |
| Next chunk of top 2 | 0.925 | 0.773 | 0.800 | 0.585 |
| Next chunk of top 3 | 0.925 | 0.773 | 0.733 | 0.576 |
| Both neighbours of top 1 | 0.925 | 0.765 | 0.800 | 0.573 |

No variant beats the current behaviour, so none was built. The baseline row reproduces the
published numbers exactly. With windows that already overlap by 10 lines, the displaced hits are
worth more than the extra context. The question is open again only if the budget grows, for
example with a paid tier or a local model.

Script: [`experiments/2026-12-11-neighbour-chunks.py`](experiments/2026-12-11-neighbour-chunks.py).
Copy it into the api container and run it with `PYTHONPATH=/app python <script> <dataset.json>...`,
with the repository indexed at the dataset's commit.

## Update (day 3): held-out questions, fusion fix, graph fixes

After the first run, three fixes followed. The method for the first one was set in advance:

1. **New questions first.** 22 held-out questions (15 CodeMind, 7 itsdangerous) on code the
   first set did not cover were labelled and committed (`938ad36`) before the fusion change.
2. **One variant, fixed in advance.** Each method's top result keeps a place in the fused list.
   No other variant was tried.
3. **Graph fixes.** Inherited methods, `super()` calls, Python generic bases, and functions inside
   object literals. These came from the first set's misses, so re-measuring those targets
   confirms the fixes; it is not a fresh measurement.

### Held-out questions, final code

Results files: `results/2026-12-10-*-heldout.json`, with the plain-RRF baseline in
`*-plain-rrf.json`.

| Set | Random | Keyword | Semantic | Hybrid | Hybrid+graph |
|---|---|---|---|---|---|
| CodeMind, 15 questions: found | 5% | 10/15 | 11/15 | **12/15** | **12/15** |
| CodeMind: MRR@8 | | 0.47 | 0.47 | **0.58** | **0.58** |
| itsdangerous, 7 questions: found | 16% | 7/7 | 7/7 | 7/7 | 7/7 |
| itsdangerous: MRR@8 | | **0.82** | 0.55 | 0.76 | **0.86** |

- **On new CodeMind questions, hybrid beats both single methods.** It found 12 of 15, against 10
  for keyword and 11 for vectors. On concept questions specifically it found 0.75, against 0.58
  for keyword and 0.67 for vectors. This reverses the first set's impression that keyword alone
  was as good. With 15 questions it is still a small margin, but it is now consistent with
  hybrid being the default.
- **The fusion change made no difference on the held-out questions:** identical results on all
  22. The situation it targets (one method's first result pushed out) did not occur in them.
- **On the original set,** the fix recovers exactly the two documented failures (c03, c06) and
  loses nothing: CodeMind hybrid goes from 18/20 to 20/20. That set revealed the problem, so this
  only confirms the mechanism.
- **Decision:** keep the fix. It removes a documented failure and hurt none of 59 questions. It
  is *not* claimed to improve accuracy in general.

Remaining held-out misses:

| Question | Missed by | Why |
|---|---|---|
| h-c06 "Which directories and files are never indexed?" | all | Vocabulary gap: the answer is the `SKIP_DIRS` / `SKIP_FILENAMES` lists. |
| h-c12 "Which job states count as still running?" | all | Vocabulary gap: the answer is `JobStatus.is_active`. |
| h-c15 "How are suggested starter questions chosen…" | semantic, hybrid | Keyword ranked it 4th; fusion dropped it. Only first results are protected. |

### Graph, after the fixes

| Repository | Before | After |
|---|---|---|
| itsdangerous (10 targets) | precision 1.00, recall 0.90 | precision 1.00, recall **1.00** (20/20) |
| CodeMind (20 targets) | 0.92 / 0.92 | 0.92 / 0.92 |

- CodeMind's two remaining differences are the labelling-rule disagreement described below. The
  analyzer now names the caller `AnswerBody.components.a`; the labels say `AnswerBody`.
- The object-literal fix shows up in Change Impact rather than in these targets. `request` in
  `frontend/lib/api.ts` now lists the 9 `api.*` methods that call it, then their callers, instead
  of 23 files that import `api.ts`.

### Across all 59 retrieval questions (final code)

| Method | Found |
|---|---|
| keyword | 53/59 |
| semantic | 49/59 |
| hybrid | 54/59 |
| hybrid+graph | 54/59 |

Across the 13 questions that name a definition, hybrid+graph ranked a relevant excerpt first in
all 13, against 6 of 13 for hybrid alone.

The rest of this document is the first run, kept as it was.

## What is measured

**Retrieval.** For each question, each method returns what chat would send to the model: at most
k = 8 excerpts within the 4,500-token excerpt budget. The methods are:

| Method | What it is |
|---|---|
| keyword | BM25 over chunks, with identifier-aware tokenization |
| semantic | vector search with `nomic-embed-text` (Ollama), relevance threshold 0.25 (chat's default before 2026-12-10) |
| hybrid | both, fused by reciprocal rank (chat's default from 2026-12-10) |
| hybrid+graph | hybrid, plus the code graph's excerpts for definitions the question names (what chat sends) |

The metrics are:

- **Found (hit@8):** the share of questions with at least one relevant excerpt.
- **Recall@8:** the share of labelled locations covered.
- **MRR@8:** the mean of 1 / rank of the first relevant excerpt.
- **Random:** the hit@8 a random ranking would get, given how many chunks overlap the labels.

An excerpt is relevant if it overlaps a labelled line range in the same file.

**The graph.** For each target definition, the graph's direct dependents (callers and
references outside tests) are compared with the hand-labelled ones, giving micro-averaged
precision and recall.

**Labels.**
- Written by Claude (the AI assistant that built the feature) by reading the source at the pinned
  commit, before running any method on the questions.
- Not yet reviewed by a second person. Review is the most useful next step for these numbers.
- The rules are in each dataset file. One matters below: a call inside an anonymous function or an
  object-literal method belongs to the nearest *named* definition around it.

**Questions not used for tuning.** No setting, prompt or algorithm was changed after seeing these
results. One change was made to the harness itself, before recording: the token budget was at
first applied only to hybrid+graph, which made the methods incomparable. It now applies to every
method.

## Results

### pallets/itsdangerous @ `672971d`

67 chunks, so random retrieval already finds an answer 21% of the time.

| Questions | Method | Found | Recall@8 | MRR@8 |
|---|---|---|---|---|
| All 17 | keyword | **17/17 (1.00)** | **0.97** | 0.66 |
| | semantic | 14/17 (0.82) | 0.79 | 0.50 |
| | hybrid | 15/17 (0.88) | 0.85 | 0.63 |
| | hybrid+graph | 15/17 (0.88) | 0.85 | **0.76** |
| 12 concept | keyword / semantic / hybrid | 1.00 / 0.83 / 0.83 | 0.96 / 0.79 / 0.79 | 0.63 / 0.51 / 0.67 |
| 5 named | keyword / semantic / hybrid / +graph | 1.00 / 0.80 / 1.00 / 1.00 | 1.00 / 0.80 / 1.00 / 1.00 | 0.72 / 0.47 / 0.55 / **1.00** |

Graph: 10 targets. Precision **1.00** (18 of 18) and recall **0.90** (18 of 20).

### ismbumbu/codemind @ `02fb288`

210 chunks; random retrieval finds an answer 6% of the time.

| Questions | Method | Found | Recall@8 | MRR@8 |
|---|---|---|---|---|
| All 20 | keyword | **19/20 (0.95)** | **0.90** | 0.67 |
| | semantic | 17/20 (0.85) | 0.80 | 0.57 |
| | hybrid | 18/20 (0.90) | 0.88 | 0.70 |
| | hybrid+graph | 18/20 (0.90) | 0.88 | **0.77** |
| 16 concept | keyword / semantic / hybrid | 0.94 / 0.88 / 0.88 | 0.88 / 0.81 / 0.84 | 0.64 / 0.59 / 0.71 |
| 4 named | keyword / semantic / hybrid / +graph | 1.00 / 0.75 / 1.00 / 1.00 | 1.00 / 0.75 / 1.00 / 1.00 | 0.80 / 0.50 / 0.66 / **1.00** |

Graph: 20 targets. Precision **0.92** (22 of 24) and recall **0.92** (22 of 24).

## What the results say

1. **Hybrid is better than the vector-only search chat used before.** On both repositories it
   found more answers (+1 question each) and ranked them higher (MRR +0.13). That justifies
   switching the default from semantic to hybrid.
2. **Keyword search alone found the most answers on both repositories.** It found 1–2 more than
   hybrid. Two of hybrid's misses (c03, c06) were ranked first by one of the two methods and lost
   in fusion; see the failures below. Hybrid ranked the answer higher on CodeMind (MRR 0.70 vs 0.67) and slightly lower on
   itsdangerous (0.63 vs 0.66). With sets this small that is a tie. The embedding model added
   little here: these are small repositories whose questions share words with the code.
   - Whether vectors help on larger codebases, or on questions phrased unlike the code, is not
     measured.
   - Hybrid stays the default because it never did worse than vectors alone. Keyword-only is not
     an option chat offers once vectors exist.
3. **Naming a definition makes the graph put it first.** For all 9 named questions, hybrid+graph
   ranked a relevant excerpt first (MRR 1.00, against 0.55–0.66 for hybrid). For questions in
   plain words the graph adds nothing, by design, and the numbers are identical.
4. **The graph's caller lists are mostly right.** It reported 42 dependents across both
   repositories; 40 were correct, and it missed 4 of 44.

### The failures, one by one

Retrieval misses (no relevant excerpt in what chat would send):

| Question | Missed by | Why |
|---|---|---|
| i02 "Are signatures compared in constant time…" | semantic, hybrid | The answer is `hmac.compare_digest` in a 5-line base-class method. Keyword search found it at rank 7; fusion pushed it out of the top 8, behind chunks both methods ranked moderately. |
| i09 "How are older signers tried when loading…" | semantic, hybrid | Keyword search found it at rank 8 (`fallback`); the same fusion effect. |
| c06 "What happens to an indexing job if the worker restarts…" | semantic, hybrid | Keyword search ranked it **first**, and fusion still dropped it. With RRF (k=60), a chunk in both candidate lists scores at least 2/(60+16), more than the 1/61 of a chunk only one method found, even at rank 1. This is a known weakness of plain reciprocal rank fusion. |
| c03 "How is source code split into chunks?" | keyword, hybrid | The mirror case: vector search ranked it **first**, keyword search did not find it, and fusion dropped it for the same reason. |
| i16, c18, c19 | semantic only | Found by keyword and by hybrid. |

Graph misses and extras:

| Target | Kind | Why |
|---|---|---|
| itsdangerous `Serializer.load_payload` | 2 missed | `TimedSerializer.loads` calls `self.load_payload`, which is inherited from `Serializer`, and `URLSafeSerializerMixin.load_payload` calls `super().load_payload`. The analyzer resolves `self.method` only within the class that defines it, and does not resolve `super()`. |
| CodeMind `findSupportingCitation`, `refFromHref` | 2 missed, 2 extra | Called inside the `a()` method of an object literal in `AnswerBody`. The analyzer reports `AnswerBody.a` (a nested definition); the labels, written beforehand, say `AnswerBody`. Arguably a labelling-rule disagreement, but it is counted as an error because that is what the rules said. |

## Next steps these results point to

*Status after day 3: the first two are done (see the update at the top); the last two remain.*

- **Keep a strong single-method hit.** Give each method's top result a guaranteed place in the
  fused list, or use weighted fusion. This would have kept c03 and c06, but any change must be
  measured on new questions, not these ones.
- **Resolve inherited methods and `super()` calls** through in-repository base classes.
- **Widen and review the labels.** Add a second reviewer, larger repositories, and questions
  phrased unlike the code, which is where vectors should matter.
- **Evaluate answers, not only excerpts.** Check citation validity and refusals. That requires
  calling the chat model, so it costs quota; this harness deliberately does not.

## Running it

```bash
docker compose exec -T api python -m app.evaluation.run app/evaluation/datasets/codemind.json > out.json
```

The repository must be indexed at the dataset's commit with complete vectors; the harness refuses
otherwise. To index it at that commit (the same pipeline as users' indexing, pinned to the commit):

```bash
docker compose exec -T worker python -m app.evaluation.reindex app/evaluation/datasets/codemind.json
```
 It calls no chat model and takes about 5 seconds per dataset.
