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
