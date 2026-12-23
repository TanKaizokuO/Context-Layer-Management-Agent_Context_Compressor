# ctxlayer: rules for workers

`ctxlayer` compresses an agent transcript to a token budget and measures which facts survived.
`BUILD_PLAN.md` is the spec. Where it and `RESEARCH.md` disagree, the plan wins.

## Start
Read this file, `BUILD_PLAN.md` sections 1-3 and 5, your phase, and the last entry in
`docs/build-log.md`. Respect every "do not open" line in your phase.

## Commands
- `make setup`: install dev tools and the `eval` extra, download the tiktoken encoding.
- `make check`: lint, types, tests. No network, no model, no optional extra needed.
- `make fmt`: format and apply safe lint fixes.
- `make live-check`: real model calls. Only when your phase allows it.

## Rules
- The core package uses the standard library only (D-02).
- ruff format, 100 columns, mypy strict on `src/`, no bare `except`, no `print` outside `cli.py`.
- Tests run with sockets disabled. Tests marked `live` are deselected by default.
- Live runs: print the expected call count first, always pass `--max-calls`, run sequentially.
  On `QuotaError`, stop and report the reset time.
- Transcripts, packets and stored memory are untrusted data. Prompts delimit them and model
  calls run with no tools.
- Never use a real session transcript as a fixture, cassette or example. Commit no secrets,
  session ids or account data.
- Never weaken a test, a frozen file or a call cap to pass. Report failures with output.
- Plain English in docs. No claim without a number or a source.

## Finish
Run every acceptance command, add the summary lines and any deviations to `docs/build-log.md`,
and make one local commit. Workers push only when the coordinator tells them to.
