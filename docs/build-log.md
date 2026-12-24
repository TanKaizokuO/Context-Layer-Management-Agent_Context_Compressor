# Build log

One entry per phase. Newest last.

## P00: Scaffold, types, token counting (2026-12-24)

Acceptance:
- `make setup && make check`: ruff clean, 7 files formatted, mypy clean on 5 source files,
  `39 passed`.
- `make check` in a fresh environment without the `eval` extra: `35 passed, 4 skipped`
  (the four skips are the tiktoken cases).
- `uv run ctxlayer --help`: prints usage, exit 0.
- `uv run --no-dev python -c "import ctxlayer"` in a fresh environment with no extras: ok.

Deviations and choices the plan did not fix:
- Added `.python-version` (3.12, the development version in section 1.2).
- ruff skips `*.md`: ruff 0.17 reformats code blocks in markdown and failed on `BUILD_PLAN.md`.
- `pyproject.toml` declares only the `eval` extra. P09 adds `lingua`, P11 adds `anthropic`.
- `Transcript.load` picks the format by suffix: `.jsonl` is JSONL, anything else is one `user`
  turn. Missing ids are numbered by turn position. Unknown JSON keys are ignored.
- `truncate_to(text, n)` is a method on each counter.
- `Budget.max_tokens` must be at least 1.
- Make targets run `uv run --frozen --offline`, so `make setup` must run first.
- The coordinator asked this worker to push, which section 5.1 normally leaves to the
  coordinator.

## P01: Model providers and call budget (2026-12-24)

Acceptance:
- `make check`: ruff clean, 17 files formatted, mypy clean on 11 source files,
  `84 passed, 1 deselected`.
- `uv run ctxlayer doctor --live --max-calls 4`, exit 0, CLI 2.1.357:
  `text call: ok (claude-haiku-5-5, 681 in / 4 out tokens, 0.7 s)`,
  `schema call: ok (claude-haiku-5-5, 1138 in / 52 out tokens, 0.9 s)`, `calls used: 2 of 4`.
- `tests/live/test_claude_code_live.py` was collected but not run: this worker's limit of 4 live
  calls was for the `doctor` check only.

Deviations and choices the plan did not fix:
- Besides the two API key variables, the child process also loses the Bedrock, Vertex and Foundry
  switches and the parent Claude Code session variables (`STRIPPED_ENV` in `claude_code.py`).
- A timeout and a missing `structured_output` count as "other failures", so they get one retry.
- `ModelResponse` has a `provider` field (kept in cassettes, so fake output stays marked).
- A provider that retries by itself exposes `on_retry`; `CallBudget` uses it to count retries.
- `CallBudget` refuses to wrap a `ReplayProvider`.
- `doctor` takes `--model` and refuses a cap below 2 before calling.
- Quota errors are recognised by status 429 or message text. This was tested with a stub only,
  not against a real limit reply.

Notes for later phases:
- Wrap order: `ReplayProvider(dir, inner=CallBudget(ClaudeCodeProvider(), n))`.
- An identical request replays the same cassette, so a retry (P07 judge) must change the prompt.
- P04: `--provider fake --max-calls 0` must work, so do not put `CallBudget` around the fake.
- P11: turn off SDK retries or call `on_retry` before each one.
- P02: add the `bench lint|stats|freeze` commands to `cli.py` (its file list omits `cli.py`).
- `input_tokens` includes Claude Code's own overhead (681 tokens for a one-line prompt).

## P02: Synthetic benchmark, frozen (2026-12-24)

Acceptance:
- `make check`: ruff clean, 21 files formatted, mypy clean on 14 source files,
  `124 passed, 1 deselected`.
- `uv run ctxlayer bench lint`: `lint: 8 scenarios, 0 issues`.
- `uv run ctxlayer bench stats`: `transcripts: 8`, `probes: 80`,
  `heuristic tokens: 7773-8697`, `frozen: hashes match`.
- Rendering in two processes with different hash seeds gave the hashes in `bench/FROZEN.json`
  (checked by `test_dataset.py`).

Deviations and choices the plan did not fix:
- Added `bench lint|stats|freeze` to `cli.py`, and the noise generators live in `eval/noise.py`,
  not in `dataset.py`. Added `DatasetError` to `errors.py`.
- Rendered turns are renumbered `t0001` onwards, so ids do not tell noise from script.
  `Rendered.turn_ids` maps a probe's `evidence_turns` to rendered ids.
- An `abstain` probe has `scorer: null` and `gold: null`.
- Lint rules added to the five in the plan: probe mix, evidence references, keyword gold
  supported by evidence, wrong value inside a gold alias, token range, at least 2 probes per
  third, one fact only in noisy tool output, 2 facts stated without a cue word, dataset shape.
  Each has a failing fixture.
- `bench freeze` refuses to overwrite changed hashes unless `DATASET_VERSION` is bumped.
- During authoring, lint caught noise words that were also gold aliases. The `log` and `table`
  pools lost "connection" and "skipped" before the first freeze.

Notes for later phases:
- P03: `number` golds are strings; parse them as `Decimal`. `dataset.normalise` is the
  normalisation from section 3.5 plus removal of thousands separators.
- Prompt and compressor work must not open `bench/scenarios/test/`.

## P03: Answering, scoring, statistics (2026-12-24)

Acceptance:
- `make check`: ruff clean, 27 files formatted, mypy clean on 17 source files,
  `349 passed, 1 deselected`, 34 s.
- Branch coverage: `score.py` 100%, `stats.py` 100%, `answer.py` 100%, measured with
  `uv run --frozen --with coverage coverage run --branch -m pytest`, then `coverage report`.
  Coverage is not a locked dependency.
- Each scoring rule of section 3.5, and each outcome, eligibility and interval rule, was removed
  in turn in a scratch copy of the code: 42 changes, and a test failed for every one.
- No model calls. `test_score.py` also scores all 72 non-abstain frozen probes: every gold value
  is `correct` and every listed wrong value is `stale`. No flaw found in the data.

Readings of section 3 where it leaves a point open:
- Abstain probes: `found=false` is `correct`, `found=true` is `wrong` (and a false memory), and an
  answer missing from the reply is `lost`.
- `found=true` with an empty answer is `lost` (except on an abstain probe).
- `stale` is decided before `correct`, for all three scorers; section 3.5 does not repeat
  `wrong_values` under `number`. A numeric wrong value also matches by value ("5432.0").
- "Whole token": a letter, digit or underscore continues a token, and so does a decimal point
  between digits. A hyphen or apostrophe ends one, so `keywords` finds "knee" in "knee-friendly".
  "36-hour" does not match the alias "36 hour".
- "The unit, if present" (`number`): a currency symbol or code before the number, a symbol after
  it, or the word after it. That word is not a unit if it only carries the sentence on ("1438
  were billed"), and a listed unit may follow within 3 words ("1438 affected baskets"), except
  after a scale word ("thousand", "k", "percent"). Known limit: "1438 affected", with no listed
  unit, is `wrong`.
- Thousands separators are commas only.
- **"not 5432" (named in the P03 test list):** section 3.5 has no negation rule, and one would
  also reject right answers such as "no duplicates". So "not 5432" is `stale` when 5432 is a
  listed wrong value, but passes when 5432 is the gold value. A test pins this.
- |E|/N counts abstain probes in N, so it cannot exceed 0.9 on the synthetic data.
- The bootstrap pools the eligible probes of the drawn transcripts. Transcripts with none take
  no part. With fewer than 2 left it returns None, because one cluster has no spread and would
  give a zero-width interval.

Deviations and choices the plan did not fix:
- `dataset.py` gained `fold` (normalisation without the outer strip), used by the scorer.
  `normalise` behaves as before and the frozen hashes match.
- A reply entry that breaks the schema raises `ProviderError`; it is not scored as `lost`.
- The answerer escapes a closing `</context>` tag inside the context.
- Wilson is tested on the four examples of Table I in Newcombe (1998). The table itself was not
  retrieved: a second source confirms the four examples come from it, and the limits in the test
  agree with the formula.

Notes for later phases:
- P04: pass `transcript.render()` for `full` and None for `none` to `answer_probes`, turn each
  `score` result into a `stats.Scored`, and compute `eligibility` once per dataset and model.
  Print "no interval" when `paired_bootstrap` returns None.
- `ratio_claude` (section 3.4) is not part of `stats.py`; the runner or report has to compute it.
