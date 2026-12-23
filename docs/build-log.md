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
