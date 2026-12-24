# The benchmark

How much of what mattered in a transcript is still there after compression? This page says how
that was measured, what came out, and how far the numbers can be trusted.
[metric.md](metric.md) defines the terms.

## Setup

For each transcript, one model answers the same questions under each condition: with the full
transcript (`full`), with no transcript (`none`), and with each compressor's packet at each budget.
A budget is a fraction of the source's tokens, and every compressor gets the same one. A packet
more than 5% over its target is cut at the target.

| | Synthetic | LongMemEval subset |
|---|---|---|
| Transcripts | 5 (test split) | 12 |
| Questions | 50: 45 about facts, 5 with no answer in the transcript | 12, one per transcript |
| Source | Written for this benchmark by an LLM, frozen before any compressor existed | [LongMemEval](https://github.com/xiaowu0162/LongMemEval), cleaned oracle file at a pinned revision |
| Selection | All | 3 of each of 4 question types, first by SHA-256 of the question id |
| Budgets | 0.25 and 0.10 | 0.25 |
| Compressors | `truncate_recent`, `random_turns`, `summary`, `ledger` | `truncate_recent`, `summary`, `ledger` |
| Scoring | Fixed rules in code, no model | An LLM judge |
| Expected model calls | 70: 50 answer, 20 compression | 87: 60 answer, 24 compression, 3 judge |

| Compressor | What it keeps |
|---|---|
| `truncate_recent` | Baseline: the end of the transcript |
| `random_turns` | Baseline: whole turns in a seeded random order, while they fit |
| `summary` | One model call that writes a summary for the token target |
| `ledger` | Facts proposed by a model. Code drops any whose quote or numbers are not in the cited turns, then packs the rest by priority |

- Answers and compression: `claude-haiku-5-5`. Judge: `claude-sonnet-5-6`. Both through the Claude
  Code command line tool, with no tools and no sampling option set.
- Token counts are tiktoken `o200k_base`, a proxy for Claude's own tokenizer. `ratio_claude` in the
  reports is the size measured by the provider's input-token counts instead.

### The judge

The judge sees the question, the gold answer and the candidate answer. Pairs from all conditions
are shuffled together, 20 per call, and it is never told the compressor or the budget. It was first
checked on 40 fixed pairs with known labels and agreed on 40 of 40
([bench/judge_calibration.json](../bench/judge_calibration.json)); below 90% the subset would be
reported as "not scored". It does not tell an outdated value from a wrong one, so both count as
corruption.

### The published run

<!-- result: run-facts -->

## Synthetic transcripts

<!-- result: synthetic-table -->

<!-- result: synthetic-reading -->

### What was lost, by category

`rationale`, `negative` and `relation` have no matching kind in the ledger, on purpose. Each
category has at most 5 eligible facts (`value`: 10), so one fact moves a cell by 0.10 to 0.20 or
more.

<!-- result: synthetic-categories -->

### Corruption and false memories

A corrupted fact is worse than a lost one: the reader has no sign that anything is missing. A false
memory is an answer to a question whose answer was never stated.

<!-- result: corruption -->

### One lost fact

<!-- result: lost-fact-example -->

## LongMemEval subset

<!-- result: longmemeval-table -->

<!-- result: longmemeval-judge-labels -->

<!-- result: longmemeval-reading -->

## Limits

What was done so that the benchmark does not flatter our own compressors:

1. **Frozen first.** The scenarios and questions were written before any compressor.
   `bench/FROZEN.json` holds their SHA-256, and a run refuses changed data.
2. **Separate test split.** Prompts were tuned on 3 other transcripts. Every live run on test data
   or on the LongMemEval subset is logged, and each report prints how many there were.
3. **No leak path.** A test checks that the compressors import nothing from the evaluation code and
   that no prompt holds a scenario name or a gold answer. Compressors get the transcript and the
   budget, and no pinned text.
4. **Facts the ledger is not built for.** 3 of the 9 categories have no ledger kind.
5. **Outside data.** Other people wrote the LongMemEval questions, and a hash chose the subset.
6. **Baselines at the same budget.**
7. **Everything is published.** All conditions, categories and failures are in the reports, whether
   our compressors win or not.

What remains:

- An LLM wrote the synthetic transcripts. Real sessions may differ in ways that matter.
- The same model family compresses, answers and judges. Text that suits one may suit the others.
- 5 transcripts and 12 questions are few. The intervals are wide, and a difference whose interval
  includes 0 is not a finding. Facts from one transcript are not independent, which the bootstrap
  allows for and the Wilson interval does not.
- The LongMemEval oracle file has only the sessions that matter for each question, so it has fewer
  distractors than the full benchmark. These numbers are not comparable with published LongMemEval
  scores.
- Each request was sent once. Whether the same request gives the same reply was not measured.
- The scoring rules do not understand negation: see
  [metric.md](metric.md#known-limit-of-the-scoring-rules).

## Test runs

Test data is run once. `bench/test_runs.jsonl` logs every live run on it as events:

| Event | Meaning |
|---|---|
| `start` | A new run. Any run of a split after its first needs `--rerun-reason`, which is recorded |
| `stop` | It ended early, with the calls made and the cause, such as `QuotaError` |
| `resume` | The same run goes on. Recorded answers are reused, so no question is asked twice |
| `complete` | All answers are in, with the calls made since the last start or resume |

A run that hits a usage limit and is resumed is still one run, because no answer is drawn a second
time. The number of runs is the number of `start` events. `calls` counts attempts, so a refused
call is included. Changing a prompt or a setting between a stop and the next start makes it a
different run, which needs a reason.

<!-- result: test-runs -->

## Reproduce

`make bench-replay` rebuilds the synthetic report from the replies in `bench/cassettes/`, with no
network and no model, and compares it byte for byte with `bench/results/tier1/synthetic/`. It needs
`make setup` first.

The LongMemEval replies quote the dataset, so they stay out of the repository. Published for that
part are the answers, the judge's labels, and the hashes of the dataset and the prompts
(`bench/results/tier1/longmemeval/`). The report can be rebuilt from those rows; checking the
answers themselves takes a live run.

### Run it live

This uses the login of the `claude` command line tool. `--dry-run` prints the plan and calls
nothing. If a run stops, the same command resumes it.

```sh
uv run ctxlayer bench run --split test \
  --compressors truncate_recent,random_turns,summary,ledger --budgets 0.25,0.10 \
  --provider claude-code --max-calls 84

uv run ctxlayer bench fetch
uv run ctxlayer bench run --split longmemeval \
  --compressors truncate_recent,summary,ledger --budgets 0.25 \
  --provider claude-code --max-calls 106
```

In this repository both splits have a `complete` run in the log once results are published, so a
further one needs `--rerun-reason "..."`. It also reuses the recorded replies; for new ones, add
`--cassettes` with an empty directory.

`uv run ctxlayer bench report RUN_DIR --publish` copies a finished run to `bench/results/tier1/`.
