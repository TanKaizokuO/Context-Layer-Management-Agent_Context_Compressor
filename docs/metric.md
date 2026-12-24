# The metric

Copied from section 3 of `BUILD_PLAN.md`. It is binding for every phase.

### 3.1 Important fact
A **fact** is one atomic statement made at one or more identifiable turns of a transcript. It is **important** when all three hold:
1. **Needed later:** the dataset has a probe question about it, written without knowledge of any compressor.
2. **Current:** it is still true at the end of the transcript. A replaced value is not important; its replacement is.
3. **Context-dependent:** the answerer gets it right with the full transcript and wrong with no transcript.

Importance therefore comes from the frozen probe set, never from what a compressor chose to keep.

### 3.2 Categories
`constraint`, `decision`, `rationale`, `value` (identifier, number, path), `outcome`, `superseded` (current value of something that changed), `negative` (tried and failed), `relation` (who or what depends on what), and `abstain` (never stated; the right answer is "not in context").
`rationale`, `negative` and `relation` have no matching ledger kind on purpose (section 3.6).

### 3.3 Procedure
For each transcript, the answerer gets the same prompt and the same questions under each condition: `full`, `none`, and each compressor at each budget. It returns `{"answers": [{"id", "found", "answer"}]}`, and is told to set `found=false` rather than guess.

Every answer gets exactly one outcome:

| Outcome | Meaning |
|---|---|
| `correct` | Passes the scorer |
| `lost` | `found=false`, or the answer is missing from the output |
| `stale` | Matches a listed superseded value |
| `wrong` | Anything else |

- Eligible set `E` = non-abstain probes that are `correct` under `full` and not `correct` under `none`. It is computed once per dataset and answerer model, then reused for every compressor.
- **Fact recall @ b** = (probes in `E` that are `correct` at budget `b`) / |E|. This is the headline metric.
- **Corruption rate @ b** = (`stale` + `wrong`) / |E|. A corrupted fact is worse than a lost one, so it is always shown beside recall.
- **False-memory rate** = abstain probes answered with `found=true` / abstain probes.
- Also report recall per category, |E|/N, and raw accuracy over all N probes. If |E|/N < 0.8, the report opens with a "weak benchmark" warning.

### 3.4 Budget and ratio
- `b` is the output size as a fraction of source tokens: 0.25 and 0.10. The compressor gets an absolute token target.
- Over target by more than 5%: the harness hard-truncates the text at the target, sets `over_budget=true`, and scores the truncated text. Pins count toward the budget.
- Benchmark token counts use tiktoken `o200k_base`. This is a proxy, because Anthropic publishes no offline tokenizer that we found (unverified). Live runs also report `ratio_claude` from the provider's own input-token usage: (condition - none) / (full - none).

### 3.5 Scoring answers
- **Synthetic probes: deterministic, no LLM.** Normalise with NFKC, casefold, collapsed whitespace, and no surrounding punctuation or leading articles. Scorer types:
  - `exact`: the answer equals an alias, or contains one as a whole-token sequence, has at most 12 tokens, and contains no `wrong_values` entry.
  - `number`: exactly one number after removing thousands separators; equal as `Decimal`; the unit, if present, is in `units`.
  - `keywords`: every group in `all_of` has at least one alias present, and no `wrong_values` entry is present.
- **LongMemEval: LLM judge**, because gold answers are free text. The judge sees only the question, gold answer and candidate answer, shuffled with a fixed seed, 20 pairs per call. It never sees the compressor name, budget or context.
- **Judge calibration:** 40 fixed pairs with known labels (20 right paraphrases, 20 wrong, stale or partial). Judge results are published only if agreement is at least 0.90; otherwise LongMemEval is reported as "not scored".
- **Uncertainty:** Wilson 95% interval for each recall, and a paired bootstrap clustered by transcript (10,000 resamples, seed 7) for the difference from `truncate_recent`. With 5 test transcripts the intervals are wide. If an interval includes 0, the text says "no measurable difference".

### 3.6 How the benchmark avoids flattering our own compressors
1. **Frozen first.** Scenarios and probes are written in P02, before any compressor exists. `bench/FROZEN.json` stores their SHA-256; a test fails on any change. A fix requires a dataset version bump and re-running every condition.
2. **Dev/test split.** Prompts are tuned on 3 dev scenarios only. Workers on P05, P06 and P09 must not open `bench/scenarios/test/`. Every live test-split run appends to `bench/test_runs.jsonl`, and the report prints how many there were.
3. **No leak path.** A test checks that `compressors/`, `ledger/` and `prompts/` import nothing from `eval/`, and that no prompt contains a scenario name or gold alias. Compressors get only the transcript, budget and pins; benchmark runs pass **no pins**.
4. **Facts our ledger is not built for.** 3 of 9 recall categories have no ledger kind.
5. **Outside data.** LongMemEval questions were written by other people. The subset is chosen by hash order, not by hand.
6. **Baselines at equal budget:** `truncate_recent`, `random_turns`, and (tier 2) `extractive`.
7. **Publish everything.** All conditions, categories and failures go in the report, wins or not. Raw answers are committed as cassettes, so anyone can rescore offline.

Known remaining bias, stated in the report: an LLM wrote the synthetic data, and the same model family compresses and answers.


Where this text leaves a point open, the reading the code takes is listed under P03 in
`docs/build-log.md`.

### Known limit of the scoring rules
The rules for synthetic probes look for values and do not understand negation. If the expected value
is 5432, the answer "not 5432" scores as `correct`. (If 5432 is a listed superseded value, the same
answer scores as `stale`.) The owner decided to keep the rule and state the limit: a negation rule
would also reject right answers that contain a negation, such as "no duplicates". So recall can be
too high where an answer denies the right value. To check for this, read the raw answers in the
published `rows.jsonl`.

### Judge labels as outcomes
For LongMemEval, `correct` stays `correct`, `declined` becomes `lost`, and `stale_or_wrong` becomes
`wrong`, because the judge does not tell the two apart. The corruption rate counts both, so it is not
affected. An answer with `found=false`, or with no text, is `lost` whatever the label.
