# Numbered excerpt lines: effect on answer citations (itsdangerous)

**Update 2026-12-13:** the run was completed (25 of 25). The full results, including the
unanswerable questions and two regressions, are in [README.md](README.md#change-1-numbered-excerpt-lines-all-25-questions).
The first-12 comparison below is kept as it was written.

**Change:** each excerpt line sent to the model starts with its line number in the file
(`200| def derive_key(...)`). The prompt asks for the full path in every citation, with an example.
Before this, the model saw only a range header (`--- path:151-214`) and counted lines itself.

**Run:** the same pipeline, model (`openai/gpt-oss-120b`) and dataset as the baseline. Groq's
200K-token daily limit stopped the run after the first **12 of 25** questions (i01–i12, all
answerable). The table compares those 12 questions in both runs, re-scored with the same scorer
(`--summarize --rescore`).

| Measure (12 questions) | Baseline | Numbered lines |
|---|---|---|
| Citations | 71 | 85 |
| Grounded (overlap a sent excerpt) | 93% | 98.8% |
| Line-accurate (backticked names in the cited lines; an upper bound) | 75% | 94.7% |
| Median lines per citation | 13.75 | 4 |
| Precision against labelled answer lines | 40.8% | 56.5% |
| Cites the labelled location | 83% | 83% (unchanged: retrieval-bound) |

**Read checks of the remaining misses:**
- **i07:** one citation has a truncated path, `tests/...:109-110`. This is a real error.
- **i02:** three citations are flagged because a sentence names `Signer` and `BadSignature` while
  citing the `timed.py` blocks that handle the timestamp. This is a limit of the heuristic, not a
  wrong location.
- **i06:** one single-line citation is flagged.

**Not yet measured:** questions i13–i25, including all 8 unanswerable questions, and whether
numbered lines change how often the model correctly says the repository lacks something. Resume
with the same command when the quota resets; the runner continues from the JSONL.
