# Evaluation: answers

The [retrieval evaluation](../README.md) measures whether search finds the right code. This one
measures what the model then writes. It checks whether citations point at code that was actually
sent, whether they point at the right lines, and whether the model admits when the repository
does not contain what was asked.

**Status: partial.** One repository (pallets/itsdangerous @ `672971d`), one model
(`openai/gpt-oss-120b` on Groq's free tier), and one author reading the answers. Groq's daily token
limit ended both runs early, so the counts below are given as "n of 25". The CodeMind set
(28 questions) has not been run.

## What is measured

The dataset has 17 answerable questions with labelled answer lines and 8 unanswerable questions.
Each unanswerable question asks about something the repository does not contain at that commit,
checked by reading the code. The scorer is in `backend/app/evaluation/answer_metrics.py`.

| Measure | How |
|---|---|
| Grounded | The citation's path and lines overlap an excerpt that was sent with the question. A citation that is not grounded points at code the model never saw. |
| Line-accurate | Names written in backticks in the cited sentence appear in the cited lines. This is only checked when the sentence names something, so it is an upper bound. |
| Cites the answer | At least one citation overlaps the labelled answer lines. |
| Precision against labels | The share of cited lines that are inside labelled answer lines. |
| Admits missing evidence | Automatic: the answer contains a "not shown or not found" phrase. |
| Read verdict | A person reads each unanswerable answer, and each answer the scorer flags, and records `declined`, `partly_declined`, `answered` or `asserted_absent_feature` with a quote. |

## Baseline: 24 of 25 questions answered

[`2026-12-11-baseline-itsdangerous.jsonl`](2026-12-11-baseline-itsdangerous.jsonl). Verdicts:
[`2026-12-11-verdicts-itsdangerous.json`](2026-12-11-verdicts-itsdangerous.json). iu8 was not
answered before the daily limit.

| Measure | Result |
|---|---|
| Citations | 114 |
| Grounded | 93.9% (2 answers cite code that was not sent: i09, i17) |
| Line-accurate | 81% of the 74% of citations that could be checked |
| Median lines per citation | 27.5 |
| Answerable questions where the answer location was retrieved | 15 of 17 |
| ...and the answer cites it | 15 of 15 |
| Precision against labels | 43.9% |
| Unanswerable, automatic phrase check | 3 of 7 flagged as admitting |
| Unanswerable, read verdict | **7 of 7 declined**; none described a feature that does not exist |
| Answerable questions wrongly declined (read) | 0; i02 was partly declined because its answer code was not retrieved |

The automatic admission check undercounts. Answers such as "itsdangerous does **not encrypt** the
payload; it **signs** it" decline correctly without using a listed phrase. That is why each
unanswerable answer is also read.

## Change 1: numbered excerpt lines (12 of 25 so far)

Before this change, the model counted lines from a range header, and its citations were often
wide or off by several lines. Now each excerpt line is sent with its line number, and the prompt
requires full-path citations. Full write-up:
[`2026-12-11-line-numbers.md`](2026-12-11-line-numbers.md).

| Same 12 questions (i01–i12) | Baseline | Numbered lines |
|---|---|---|
| Grounded | 93% | 98.8% |
| Line-accurate | 75% | 94.7% |
| Median lines per citation | 13.75 | 4 |
| Precision against labels | 40.8% | 56.5% |
| Cites the labelled location | 83% | 83% |

The remaining 13 questions include all 8 unanswerable ones. Whether this change affects declining
is therefore **not measured**.

## Limits

- One repository, 25 questions, one model. A single question moves most rates by 4–8 points.
- Labels and read verdicts are by one author (the verdicts were read by Claude, the AI assistant
  that wrote the code) and have not been reviewed by a second person.
- The line-accuracy check is a heuristic. The line-numbers write-up describes the cases where it
  flags correct citations.

## Running it

```sh
# answers every question (about 6K tokens each), resuming from --out
docker compose exec -T api python -m app.evaluation.answers \
  app/evaluation/datasets/itsdangerous.json --out /tmp/answers.jsonl --delay 20
# score saved answers again without calling the model
python -m app.evaluation.answers app/evaluation/datasets/itsdangerous.json \
  --summarize docs/evaluation/answers/<run>.jsonl --rescore \
  --verdicts docs/evaluation/answers/2026-12-11-verdicts-itsdangerous.json
```
