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

| | Synthetic | LongMemEval subset |
|---|---|---|
| Run id | `test-claude-code-658dfc18` | `longmemeval-claude-code-0776cb6b` |
| Date (UTC) | 2026-12-24, 08:45:07 to 08:53:20 | 2026-12-24, 08:53:20 to 09:02:10 |
| Commit | `903b6b40e161aa347503414a660b6b14a88db593` | the same, `-dirty` |
| Claude Code CLI | 2.1.358 | 2.1.358 |
| Answers and compression | `claude-haiku-5-5` | `claude-haiku-5-5` |
| Judge | none | `claude-sonnet-5-6` |
| Calls | 8 before the stop, 53 after the resume (expected 70) | 87 (expected 87) |

The operator stopped the synthetic run after 8 calls and then resumed it. The LongMemEval run
started from a dirty tree: only docs were changed and result files added.

The expected count includes a compressor's call once per budget. An identical request reuses the
recorded reply, so fewer calls can be made than expected.

## Synthetic transcripts

43 of the 50 questions are eligible (0.86).

| Condition | Fact recall (95% Wilson) | Minus truncate_recent (95% bootstrap) | Corruption | False memory | Raw accuracy | Size / source | Over budget |
|---|---|---|---|---|---|---|---|
| full | 1.00 [0.92, 1.00] | - | 0.00 | 0.00 | 0.96 | 1.00 | 0 |
| none | 0.00 [0.00, 0.08] | - | 0.00 | 0.00 | 0.10 | 0.00 | 0 |
| truncate_recent@0.25 | 0.23 [0.13, 0.38] | - | 0.02 | 0.00 | 0.32 | 0.25 | 0 |
| truncate_recent@0.1 | 0.09 [0.04, 0.22] | - | 0.00 | 0.00 | 0.20 | 0.10 | 0 |
| random_turns@0.25 | 0.70 [0.55, 0.81] | +0.47 [+0.34, +0.57] | 0.07 | 0.00 | 0.72 | 0.23 | 0 |
| random_turns@0.1 | 0.79 [0.65, 0.89] | +0.70 [+0.60, +0.77] | 0.00 | 0.00 | 0.80 | 0.08 | 0 |
| summary@0.25 | 0.95 [0.85, 0.99] | +0.72 [+0.68, +0.76] | 0.05 | 0.00 | 0.94 | 0.11 | 0 |
| summary@0.1 | 1.00 [0.92, 1.00] | +0.91 [+0.88, +0.95] | 0.00 | 0.00 | 0.98 | 0.07 | 0 |
| ledger@0.25 | 0.84 [0.70, 0.92] | +0.60 [+0.45, +0.73] | 0.05 | 0.00 | 0.84 | 0.07 | 0 |
| ledger@0.1 | 0.84 [0.70, 0.92] | +0.74 [+0.64, +0.85] | 0.05 | 0.00 | 0.84 | 0.07 | 0 |

The full report is
[bench/results/tier1/synthetic/report.md](../bench/results/tier1/synthetic/report.md).

- **The one-call `summary` beat our `ledger`:** 0.95 against 0.84 at a budget of 0.25, and 1.00
  against 0.84 at 0.10. On the development set the ledger had been ahead (0.96 against 0.92), so
  that lead did not hold. The report gives no interval for `summary` minus `ledger`, so we do not
  claim that the difference is significant.
- `summary`, `ledger` and `random_turns` scored above `truncate_recent` at both budgets, and none of
  those intervals includes 0.
- `ledger@0.25` and `ledger@0.1` are the same packets, because the ledger fitted under the smaller
  budget.
- `summary@0.1` scoring above `summary@0.25` is within noise.

**`random_turns` scored high (0.70 and 0.79).** This limits what the synthetic set shows. Each test
transcript has exactly 5 turns over 100 tokens (generated tool output), and they hold 92% to 94% of
the tokens. At 0.10 the baseline dropped all 5 and kept every short conversation turn in all 5
transcripts. At 0.25 it kept one large turn, and in 3 of 5 transcripts it lost short ones. So the
synthetic set mainly measures leaving out bulky tool output. It does not show how the compressors do
when the conversation itself is long. The weak category of `random_turns` is `value` (0.30 and
0.20), whose facts sit inside tool output. LongMemEval has long conversations, but only 12
questions.

### What was lost, by category

`rationale`, `negative` and `relation` have no matching kind in the ledger, on purpose. Each
category has at most 5 eligible facts (`value`: 10), so one fact moves a cell by 0.10 to 0.20 or
more.

| Category | full | none | truncate_recent@0.25 | truncate_recent@0.1 | random_turns@0.25 | random_turns@0.1 | summary@0.25 | summary@0.1 | ledger@0.25 | ledger@0.1 |
|---|---|---|---|---|---|---|---|---|---|---|
| constraint | 1.00 | 0.00 | 0.00 | 0.00 | 0.80 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| decision | 1.00 | 0.00 | 0.60 | 0.20 | 1.00 | 1.00 | 1.00 | 1.00 | 0.80 | 0.80 |
| negative | 1.00 | 0.00 | 0.00 | 0.00 | 0.60 | 1.00 | 1.00 | 1.00 | 0.80 | 0.80 |
| outcome | 1.00 | 0.00 | 1.00 | 0.75 | 1.00 | 1.00 | 1.00 | 1.00 | 0.75 | 0.75 |
| rationale | 1.00 | 0.00 | 0.00 | 0.00 | 0.80 | 0.80 | 1.00 | 1.00 | 0.60 | 0.60 |
| relation | 1.00 | 0.00 | 0.40 | 0.00 | 0.80 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| superseded | 1.00 | 0.00 | 0.00 | 0.00 | 0.75 | 1.00 | 0.75 | 1.00 | 0.75 | 0.75 |
| value | 1.00 | 0.00 | 0.10 | 0.00 | 0.30 | 0.20 | 0.90 | 1.00 | 0.90 | 0.90 |

### Corruption and false memories

A corrupted fact is worse than a lost one: the reader has no sign that anything is missing. A false
memory is an answer to a question whose answer was never stated.

No condition had a false memory on the synthetic set. The corruption rates are in the tables. These
are the corrupted eligible answers of `summary` and `ledger` on the synthetic set:

| Condition | Transcript, question | Outcome | Answer |
|---|---|---|---|
| `summary@0.25` | `test-napping-review` q6 | `stale` | "January 16 (supersedes January 9)" |
| `summary@0.25` | `test-thumbnail-backlog` q3 | `wrong` | "231904 (11-10 snapshot, from the older log block)" |
| `ledger@0.25`, `ledger@0.1` | `test-napping-review` q6 | `stale` | "January 16 (moved from January 9)." |
| `ledger@0.25`, `ledger@0.1` | `test-report-module-split` q5 | `wrong` | "fiscal_week_offset(), which reads the local timezone, made the golden test test_q4_boundary differ between runs." |

Not all of these are wrong values. Both q6 answers give the current date, but the scoring rules mark
any answer that names the replaced one. The q5 answer names the right function in a sentence longer
than the 12 tokens that an `exact` answer may have. The `summary` answer to q3 is a real outdated
reading. The scores follow the fixed rules and were not adjusted.

On LongMemEval, `summary` and `ledger` each had corruption 0.10. Both answered `gpt4_7fce9456`
wrongly. The set has no questions without an answer, so false memory is not measured.

### One lost fact

`test-thumbnail-backlog`, question q4, category `negative` (the ledger has no kind for it).

| | |
|---|---|
| Question | "Which first mitigation was tried and had no effect on the queue?" |
| Gold answer | A rollback ("rollback", "rolled back", "reverted" and similar are accepted) |
| `full` | "Rolling back image-resizer 2.41.0 to 2.40.3" |
| `summary@0.25` | "Rolling back image-resizer to 2.40.3" |
| `ledger@0.25`, `ledger@0.1` | Not found |

The ledger packet was 651 tokens, under its target of 3139 at 0.25. The rows do not say whether the
model never proposed the fact or a check dropped it.

## LongMemEval subset

10 of the 12 questions are eligible (0.83).

| Condition | Fact recall (95% Wilson) | Minus truncate_recent (95% bootstrap) | Corruption | False memory | Raw accuracy | Size / source | Over budget |
|---|---|---|---|---|---|---|---|
| full | 1.00 [0.72, 1.00] | - | 0.00 | n/a | 0.83 | 1.00 | 0 |
| none | 0.00 [0.00, 0.28] | - | 0.00 | n/a | 0.00 | 0.00 | 0 |
| truncate_recent@0.25 | 0.10 [0.02, 0.40] | - | 0.00 | n/a | 0.08 | 0.25 | 0 |
| summary@0.25 | 0.90 [0.60, 0.98] | +0.80 [+0.50, +1.00] | 0.10 | n/a | 0.75 | 0.13 | 0 |
| ledger@0.25 | 0.70 [0.40, 0.89] | +0.60 [+0.30, +0.90] | 0.10 | n/a | 0.58 | 0.10 | 0 |

| Question type | full | none | truncate_recent@0.25 | summary@0.25 | ledger@0.25 |
|---|---|---|---|---|---|
| knowledge-update | 1.00 | 0.00 | 0.00 | 1.00 | 0.50 |
| multi-session | 1.00 | 0.00 | 0.00 | 0.50 | 0.00 |
| single-session-user | 1.00 | 0.00 | 0.33 | 1.00 | 1.00 |
| temporal-reasoning | 1.00 | 0.00 | 0.00 | 1.00 | 1.00 |

The full report is
[bench/results/tier1/longmemeval/report.md](../bench/results/tier1/longmemeval/report.md).

The judge's labels over all 12 questions, eligible or not. It agreed with 40 of 40 calibration
pairs. `stale_or_wrong` counts as corruption and `declined` as lost. An answer given as not found is
always lost.

| Condition | correct | stale_or_wrong | declined |
|---|---|---|---|
| full | 10 | 1 | 1 |
| none | 0 | 0 | 12 |
| truncate_recent@0.25 | 1 | 1 | 10 |
| summary@0.25 | 9 | 2 | 1 |
| ledger@0.25 | 7 | 2 | 3 |

- **The one-call `summary` beat our `ledger` here too:** 0.90 against 0.70. The report gives no
  interval for `summary` minus `ledger`, so we do not claim that the difference is significant.
- Both scored above `truncate_recent`, and neither interval includes 0.
- The ledger's losses are in the `knowledge-update` and `multi-session` types. Each type has 3
  questions, so a cell says little.
- With 10 eligible questions, one question moves recall by 0.10.

## Trade-off

The tier 2 run adds two compressors that call no model, at the same budgets:

| Compressor | What it keeps |
|---|---|
| `extractive` | Baseline: the sentences and lines that score best by TF-IDF, digits, identifiers and paths |
| `lingua` | The words that the LLMLingua-2 model keeps, turn by turn ([lingua.md](lingua.md)) |

`ctxlayer bench tradeoff` merges their rows with tier 1's into
`bench/results/tier2/tradeoff.{md,json}`. `full` and `none`, and so the eligible set, are tier 1's.
It refuses when the dataset hash, the answerer model or the answer-prompt hash differ, or on
LongMemEval the judge model or judge prompt, and names the field. A compressor with no result shows
`not run`.

- Cost is an estimate from Anthropic's
  [list prices](https://platform.claude.com/docs/en/about-claude/pricing), read on 2026-12-24, not a
  bill. A model that is not in the price table shows `n/a`.
- Break-even turns = compression cost / (tokens saved x input price per token): the number of later
  requests that must send the packet instead of the source to repay compressing. It ignores prompt
  caching. Cached input is cheaper, so with caching the real break-even comes later. A compressor
  that costs nothing and saves tokens has 0.0. It is `n/a` when a price is unknown or nothing is
  saved.
- Local latency is elapsed compute time without model loading. API latency includes the network.
  They are not comparable.

Local latency was measured on: an Intel Core Ultra 9 285H,
with the run limited to 4 of its 16 cores at low priority (`nice` 10) to keep the machine cool, and
other programs running. An unrestricted run should be faster.

### Synthetic transcripts, trade-off

| Condition | Size / source | ratio_claude | Fact recall (95% Wilson) | Corruption | Local latency, median / max (s) | API latency, median / max (s) | Model calls | Compression cost per transcript (USD) | Break-even turns |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| truncate_recent@0.25 | 0.25 | 0.25 | 0.23 [0.13, 0.38] | 0.02 | n/a | - | 0 | 0.0000 | 0.0 |
| truncate_recent@0.1 | 0.10 | 0.10 | 0.09 [0.04, 0.22] | 0.00 | n/a | - | 0 | 0.0000 | 0.0 |
| random_turns@0.25 | 0.23 | 0.31 | 0.70 [0.55, 0.81] | 0.07 | n/a | - | 0 | 0.0000 | 0.0 |
| random_turns@0.1 | 0.08 | 0.08 | 0.79 [0.65, 0.89] | 0.00 | n/a | - | 0 | 0.0000 | 0.0 |
| summary@0.25 | 0.11 | 0.11 | 0.95 [0.85, 0.99] | 0.05 | - | 14.34 / 17.40 | 5 | 0.0033 | 3.5 |
| summary@0.1 | 0.07 | 0.08 | 1.00 [0.92, 1.00] | 0.00 | - | 10.31 / 12.91 | 5 | 0.0027 | 2.8 |
| ledger@0.25 | 0.07 | 0.06 | 0.84 [0.70, 0.92] | 0.05 | - | 17.89 / 18.34 | 5 | 0.0039 | 4.0 |
| ledger@0.1 | 0.07 | 0.06 | 0.84 [0.70, 0.92] | 0.05 | - | 17.89 / 18.34 | 5 | 0.0039 | 4.0 |
| extractive@0.25 | 0.25 | 0.25 | 0.77 [0.62, 0.87] | 0.02 | 0.04 / 0.07 | - | 0 | 0.0000 | 0.0 |
| extractive@0.1 | 0.10 | 0.11 | 0.72 [0.57, 0.83] | 0.07 | 0.03 / 0.06 | - | 0 | 0.0000 | 0.0 |
| lingua@0.25 | 0.25 | 0.22 | 0.12 [0.05, 0.24] | 0.09 | 226.15 / 239.67 | - | 0 | 0.0000 | 0.0 |
| lingua@0.1 | 0.10 | 0.08 | 0.00 [0.00, 0.08] | 0.00 | 180.70 / 209.14 | - | 0 | 0.0000 | 0.0 |

### LongMemEval subset, trade-off

| Condition | Size / source | ratio_claude | Fact recall (95% Wilson) | Corruption | Local latency, median / max (s) | API latency, median / max (s) | Model calls | Compression cost per transcript (USD) | Break-even turns |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| truncate_recent@0.25 | 0.25 | 0.25 | 0.10 [0.02, 0.40] | 0.00 | n/a | - | 0 | 0.0000 | 0.0 |
| summary@0.25 | 0.13 | 0.13 | 0.90 [0.60, 0.98] | 0.10 | - | 7.55 / 12.48 | 12 | 0.0018 | 3.8 |
| ledger@0.25 | 0.10 | 0.09 | 0.70 [0.40, 0.89] | 0.10 | - | 15.34 / 27.14 | 12 | 0.0029 | 6.0 |
| extractive@0.25 | 0.25 | 0.25 | 0.40 [0.17, 0.69] | 0.00 | 0.02 / 0.14 | - | 0 | 0.0000 | 0.0 |
| lingua@0.25 | 0.24 | 0.25 | 0.60 [0.31, 0.83] | 0.00 | 69.74 / 225.21 | - | 0 | 0.0000 | 0.0 |

Findings:

- **`extractive` kept much of the synthetic set but less of the outside data:** recall 0.77 and 0.72
  on the synthetic transcripts, 0.40 on LongMemEval. On the synthetic set that is about what keeping
  random turns gives (0.70 and 0.79).
- **`lingua` was the reverse:** 0.12 and 0.00 on the synthetic transcripts, 0.60 on LongMemEval. It
  cuts every turn at the same rate, while the synthetic set rewards leaving out bulky tool output.
  At 0.10 it did no better than an empty context, and all 5 transcripts were still over the budget
  and were cut at it; at 0.25, 1 of 5 was.
- **`summary` and `ledger` have the higher recall on both sets.** With 10 eligible LongMemEval
  questions the intervals overlap, so the gap to `lingua` there (0.60 against 0.70 and 0.90) is not
  a finding.
- **They repay their cost after 2.8 to 6.0 later requests**, without prompt caching.
- **`lingua` has no API cost but is slow:** a median of 226 s per synthetic transcript at 0.25,
  under the restricted CPU described above.

## When to use which

This holds what the tier 1 results and Anthropic's documentation support.

- **`summary` or `ledger`:** `summary` had the higher fact recall on both sets (0.95 against 0.84,
  and 0.90 against 0.70, at a budget of 0.25). There is no interval for that difference. The
  `ledger` packets were smaller (0.07 against 0.11 of the source, and 0.10 against 0.13), but
  making them took more output tokens and more time. The ledger also cites the turns behind each
  fact and drops facts whose quote or numbers are not in them; the benchmark does not measure the
  value of that.
- **Keeping only the end** (`truncate_recent`) lost most of the facts: recall 0.23 and 0.10.
- **When the bulk is tool output**, much is gained by leaving it out: on the synthetic set, keeping
  random turns alone scored 0.70 and 0.79. That set mainly measures this, so it does not say how
  the compressors do on a long conversation.
- **Anthropic's built-in [compaction](https://platform.claude.com/docs/en/build-with-claude/compaction)**
  was not measured. It is a beta feature of the API, run by the server, either
  [on demand](https://platform.claude.com/docs/en/build-with-claude/compaction-on-demand) or at a
  token threshold (by default 150,000 tokens, at least 50,000, as read on 2026-12-24). It accepts
  custom instructions. Prefer it if you call the API yourself and want the live conversation
  compacted, which this tool cannot do. The transcripts here are all below that minimum, so these
  results say nothing about which of the two keeps more.

- **Without model calls:** `extractive` takes well under a second and needs no extra install, but it
  lost more than half of the LongMemEval facts. Use it where text cannot be sent to a model, or as a
  fallback. `lingua` had the higher recall on LongMemEval (0.60 against 0.40, with overlapping
  intervals) and far lower recall on the tool-heavy synthetic set (0.12 against 0.77). It also takes
  minutes per long transcript on a CPU, so these results give little reason to choose it for agent
  sessions.
- **For a packet that is sent only once or twice more**, paying for `summary` or `ledger` does not
  repay itself: break-even was 2.8 to 6.0 later requests.

## Limits

What was done so that the benchmark does not flatter our own compressors:

1. **Frozen first.** The scenarios and questions were written before any compressor.
   `bench/FROZEN.json` holds their SHA-256, and a run refuses changed data.
2. **Separate test split.** Prompts were tuned on 3 other transcripts. Every live run on test data
   or on the LongMemEval subset is logged, and each report prints how many there were. A tier 1
   report counts the tier 1 runs only; see [Test runs](#test-runs).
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
- The synthetic set mainly measures leaving out bulky tool output. Each test transcript has exactly
  5 turns over 100 tokens that hold 92% to 94% of the tokens, so `random_turns` scored 0.70 and
  0.79. It does not show how the compressors do when the conversation itself is long.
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

## Cross-session evaluation

Does a ledger kept from earlier sessions help answer questions later? **Illustrative only:** two
scenarios, 34 questions, one run, no interval.

### Design

Each scenario is two sessions. Session 1 states facts. Session 2 changes some of them and adds
others. The questions come after session 2 and are asked under two conditions:

| Condition | The answerer reads |
|---|---|
| `loaded_ledger` | The facts saved over both sessions: the ledger is updated after each session, then loaded |
| `session2_only` | The text of session 2 |

Both use the same questions, answerer (`claude-haiku-5-5`), answer prompt and scoring rules as the
synthetic set, and the same budget of 4,000 tokens. The budget did not bind: the loaded packets
were 877 and 909 tokens, session 2 was 3,019 and 2,772.

Each scenario has 5 questions about facts only session 1 states, 5 about facts session 2 changed,
5 about facts only session 2 states and 2 whose answer is in neither. `session2_only` cannot know
a fact that only session 1 states, so its score on those is fixed by the design and is not a
finding. The scenarios and questions were frozen in `bench/FROZEN.json` (section `sessions`)
before any model call. An update is one call that reads the new session and the stored facts and
may say which of them a new fact replaces.

### Result

| Probe type | `loaded_ledger` | `session2_only` |
|---|---|---|
| Stated only in session 1 | 10/10 | 0/10 (by design) |
| Changed in session 2 | 7/10 | 10/10 |
| Stated only in session 2 | 10/10 | 10/10 |
| Never stated | 4/4 | 4/4 |
| All stated facts | 27/30 | 20/30 |

For a question with no answer, correct means the answerer said so. The full table, every wrong
answer and both packets are in [bench/results/tier3/sessions/](../bench/results/tier3/sessions/).

**On changed facts the ledger did worse than reading session 2.** It answered 3 of the 10 with the
old value: the backup start time, the number of days snapshots are kept, and the trip budget.

### Why the three were stale

In all three the model proposed the new value and named the stored fact it replaces. It also wrote
the old value into the new fact's text:

| New fact as proposed (shortened) | Not in the cited turn |
|---|---|
| "start at 01:15 instead of the old 22:30 nightly time" | 22, 30 |
| "kept for 75 days ..., replacing the earlier 60-day retention" | 60 |
| "capped the whole trip budget at £8,750, reduced from £9,500" | 9500 |

The ledger's check drops a fact with a number that its cited turns do not hold, so each new fact
was dropped, the link with it, and the old fact stayed active. The check did what it was written
to do; it was not written for a fact that describes a change. Nothing was changed after seeing
this: a fix needs a new run to be measured.

### What this does not show

- That a ledger beats keeping the text. No condition read both sessions, which together are about
  5,400 to 5,800 tokens and over the budget, so there is no comparison with a truncated or
  summarised history.
- Anything about a tight budget, since neither context came near it.
- Fact recall as [metric.md](metric.md) defines it: there are no `full` and `none` runs.
- How real sessions behave. The scenarios were written by an LLM of the same family as the
  extractor and answerer, after the ledger's code existed. Each session is 2,600 to 2,900 tokens,
  85% to 89% of them in filler tool output.

The run used 8 model calls, the planned number, on 2026-12-26 (06:06:57 to 06:08:06 UTC), Claude
Code CLI 2.1.358, from commit `74dd72f` with a dirty tree (docs, build files and tests). It is
logged in `bench/test_runs.jsonl` under the split `sessions`.

## Test runs

Each compressor is run on test data once. `bench/test_runs.jsonl` logs every live run on it as
events:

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

Each split has one run of the tier 1 compressors. Running the tier 2 compressors is a further run
on the same data, and needs `--rerun-reason`. A tier 1 report counts only the runs without
`extractive` or `lingua`: its "1" is the tier 1 run, not every use of the test data. The
trade-off table counts all runs.

Live runs on each split, all compressors: 2 on `test` and 2 on
`longmemeval`, one per tier.

The log for the tier 1 results:

| Time (UTC, 2026-12-24) | Split | Event | Calls | Note |
|---|---|---|---|---|
| 08:45:07 | `test` | `start` | | |
| 08:46:00 | `test` | `stop` | 8 | `KeyboardInterrupt`: stopped by the operator |
| 08:46:23 | `test` | `resume` | | |
| 08:53:20 | `test` | `complete` | 53 | |
| 08:53:20 | `longmemeval` | `start` | | Dirty tree |
| 09:02:10 | `longmemeval` | `complete` | 87 | |

The log for tier 2:

| Time (UTC, 2026-12-24) | Split | Event | Calls | Note |
|---|---|---|---|---|
| 10:17:28 | `test` | `start` | | Tier 2 compressors, added after the tier 1 run |
| 10:53:31 | `test` | `complete` | 20 | |
| 10:53:33 | `longmemeval` | `start` | | Same reason. Dirty tree |
| 11:09:24 | `longmemeval` | `complete` | 27 | |

The [cross-session evaluation](#cross-session-evaluation) has its own split, with one run:

| Time (UTC, 2026-12-26) | Split | Event | Calls | Note |
|---|---|---|---|---|
| 06:06:57 | `sessions` | `start` | | Dirty tree |
| 06:08:06 | `sessions` | `complete` | 8 | |

## Reproduce

`make bench-replay` rebuilds the synthetic report from the replies in `bench/cassettes/`, with no
network and no model, and compares it byte for byte with `bench/results/tier1/synthetic/`. It does
the same for the cross-session result, packets included, with `bench/results/tier3/sessions/`. It
needs `make setup` first.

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

`uv run ctxlayer bench report RUN_DIR --publish` copies a finished run to `bench/results/tier1/`,
or to `tier2/` for a run of `extractive` and `lingua`. It refuses a run that mixes the two.

### Run tier 2 live

```sh
make setup-lingua

uv run ctxlayer bench run --split test \
  --compressors lingua,extractive --budgets 0.25,0.10 \
  --provider claude-code --max-calls 30 \
  --rerun-reason "tier 2 compressors, added after the tier 1 run"

uv run ctxlayer bench fetch
uv run ctxlayer bench run --split longmemeval \
  --compressors lingua,extractive --budgets 0.25 \
  --provider claude-code --max-calls 51 \
  --rerun-reason "tier 2 compressors, added after the tier 1 run"

# for each of the two run directories that were written
uv run ctxlayer bench report bench/results/RUN_ID --publish

uv run ctxlayer bench tradeoff
```

| Run | Planned calls (`--max-calls` must cover them) | Expected live calls |
|---|---|---|
| Synthetic | 30 answers | 20: `full` and `none` come from `bench/cassettes/` |
| LongMemEval | 48 answers + 3 judge | 27: `full` and `none` come from `bench/cassettes-longmemeval/` |

Without the local LongMemEval replies, `full` and `none` are asked again, 51 calls in all. The
table still uses tier 1's rows for them. The judge labels all answers of a run together, so it is
asked again for every pair.
