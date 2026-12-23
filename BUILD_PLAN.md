# Context Layer Management: Build Plan

Status: plan for phase-by-phase build. Written 2026-12-24.
Inputs: `README.md` (the idea) and `RESEARCH.md` (cited as "R§N"). Where this plan and RESEARCH.md disagree, this plan wins (section 5.2).
Audience: Claude Sonnet workers, one phase per session, at most about 10 files or 30 edits each.
Schedule: tiers 1 and 2 on 26-28 December 2026; tier 3 in January if time allows. Each tier ends as a working, tested, documented product.

---

## 1. Summary, stack, repo layout

### 1.1 Summary
`ctxlayer` compresses an agent's transcript to a token budget and measures which facts survived. It has three parts:
- **Compressors** behind one interface: an LLM summary, a fact ledger with provenance, and (tier 2) LLMLingua-2 with an extractive fallback.
- **A fact-recall harness** that asks the same questions before and after compression, at a fixed budget, against baselines.
- **An Agent Skill** (tier 2) that main agents and sub-agents can load, and (tier 3) a store that keeps the ledger across sessions.

The claim is a measured recall number with its limits, never "retains all facts". If a baseline beats our compressor, the report says so.

What it cannot do: a skill cannot shrink the live window of the agent that runs it. It produces a **packet**, a short text used after a context reset, in a sub-agent's prompt, or as a sub-agent's return value.

### 1.2 Stack

| Layer | Choice |
|---|---|
| Language | Python 3.12 for development, `requires-python >= 3.11`, `uv` with a committed lockfile, `src/` layout |
| Core package | **Standard library only** (dataclasses, argparse, json), so the skill can bundle it (D-02) |
| Extras | `eval` (tiktoken), `lingua` (torch CPU, llmlingua, transformers), `anthropic` (SDK) |
| Dev | pytest, pytest-socket, ruff, mypy (strict on `src/`), `skills-ref==0.1.1` |
| Models | Answerer and compressor `claude-haiku-5-5`; judge `claude-sonnet-5-6`; both configurable |
| Benchmark data | Own synthetic agent transcripts, plus a small LongMemEval subset downloaded at a pinned revision |

### 1.3 Repository layout (repo root = this directory)
```
context-layer-management/
  AGENTS.md  CLAUDE.md ("@AGENTS.md")  README.md  RESEARCH.md  BUILD_PLAN.md  LICENSE
  pyproject.toml  uv.lock  Makefile  .gitignore
  src/ctxlayer/
    types.py  tokens.py  errors.py  cli.py
    providers/     base.py fake.py replay.py claude_code.py anthropic_api.py(P11) budget.py
    compressors/   base.py baselines.py summary.py ledger.py extractive.py(P09) lingua.py(P09)
    ledger/        model.py extract.py verify.py pack.py
    prompts/       summary.md ledger_extract.md      # loaded with importlib.resources
    memory/        paths.py store.py sessions.py scrub.py sdk_adapter.py   (tier 3)
    eval/          dataset.py answer.py score.py judge.py longmemeval.py runner.py stats.py report.py
  bench/
    scenarios/dev/*.json  scenarios/test/*.json  FROZEN.json
    longmemeval_ids.json  judge_calibration.json
    cassettes/  results/  test_runs.jsonl
  skills/compress-context/   SKILL.md  scripts/  references/    (tier 2)
  docs/   decisions.md  metric.md  benchmark.md  build-log.md
  tests/  unit/  integration/  live/
```

---

## 2. Scope

### 2.1 Tiers

| Tier | Product at the end | Phases |
|---|---|---|
| 1 | A CLI that compresses a transcript with a summary or a verified fact ledger, and a reproducible recall report against baselines | P00-P08 |
| 2 | Adds LLMLingua-2, the full trade-off table, a paid-API provider, and an installable Agent Skill | P09-P12 |
| 3 | Adds a `/memories` backend with path-traversal protection and ledgers that persist across sessions | P13-P15 |

### 2.2 Deferred (list in the README under "What I'd do next")
MCP server wrapper; learned compression guidelines (ACON-style); a dashboard; cross-vendor models; LoCoMo (non-commercial licence); LongMemEval S and M; LongMemEval-V2; a hybrid compressor (ledger plus LLMLingua on tool output); a benchmark against Anthropic's server-side compaction (needs an API key; P11 leaves the provider ready).

### 2.3 If time runs out
- Cut order inside tier 1: `random_turns` baseline, then the 0.10 budget. Never cut the frozen dataset, the controls, or the truncation baseline.
- Tier 2 without P09 still ships: the table covers the tier 1 compressors and the skill does not need torch.

---

## 3. The metric (binding for every phase; P03 copies this into `docs/metric.md`)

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

---

## 4. Phases

### 4.0 Index, dependencies and live calls

| Phase | Tier | Title | Depends on | Live calls (expected / hard cap) |
|---|---|---|---|---|
| P00 | 1 | Scaffold, types, token counting | - | 0 |
| P01 | 1 | Model providers and call budget | P00 | 2 / 4 |
| P02 | 1 | Synthetic benchmark, frozen | P00 | 0 |
| P03 | 1 | Answering, scoring, statistics | P01, P02 | 0 |
| P04 | 1 | Compressor interface, baselines, runner, report | P03 | 0 |
| P05 | 1 | LLM summary compressor | P04 | 18 / 22 |
| P06 | 1 | Fact ledger compressor | P04 | 18 / 22 |
| P07 | 1 | LongMemEval subset and judge | P04 | 2 / 4 |
| P08 | 1 | Tier 1 live run, report, README | P05-P07 | 157 / 190 |
| P09 | 2 | LLMLingua-2 and extractive fallback | P04 | 0 |
| P10 | 2 | Trade-off table | P08, P09 | 46 / 60 |
| P11 | 2 | Anthropic API provider | P01 | 0 |
| P12 | 2 | Agent Skill packaging | P06 | 2 / 4 agent runs |
| P13 | 3 | `/memories` store and path safety | P00 | 0 |
| P14 | 3 | Session persistence, CLI, SDK adapter | P06, P13 | 0 |
| P15 | 3 | Cross-session evaluation and docs | P14, P08 | 8 / 12 |

Parallel sets: {P01, P02}, {P05, P06, P07, P09, P11}, {P10, P12}. Workers in parallel must use separate git worktrees. Only the phase that owns a shared file (`cli.py`, `Makefile`, `pyproject.toml`) edits it freely; others add only their own lines.
Day plan: 26 Dec P00-P04; 27 Dec P05-P09; 28 Dec P10-P12.

---

### P00 [Tier 1]: Scaffold, types, token counting
- **Files:** `pyproject.toml`, `Makefile`, `.gitignore`, `AGENTS.md`, `CLAUDE.md`, `LICENSE` (MIT, D-12), `src/ctxlayer/{__init__,types,tokens,errors,cli}.py`, `docs/{decisions,build-log}.md`, `tests/unit/{test_types,test_tokens}.py`.
- **Behaviour:**
  - `types.py`, frozen dataclasses with `to_dict`/`from_dict`:
    - `Turn(id, role, content, name=None, ts=None)`; role is `user|assistant|tool|system`; `id` is unique and defaults to `t0001`, `t0002`, ...
    - `Transcript(id, turns)`, with `render()` giving `[t0001 user] text` blocks.
    - `Budget(max_tokens)`; `Usage(calls, input_tokens, output_tokens, latency_s, cost_usd_est)`, addable.
  - `Transcript.load(path)` reads JSONL (one turn per line) or plain text (one `user` turn). Bad JSON raises `TranscriptError` with the line number. Duplicate ids raise.
  - `tokens.py`: `TokenCounter` protocol; `HeuristicCounter` (`ceil(utf8_bytes / 4)`, offline, the default) and `TiktokenCounter` (lazy import, `eval` extra). `truncate_to(text, n)` never splits a code point.
  - `errors.py`: `CtxError` base; `TranscriptError`, `BudgetError`, `ProviderError`, `QuotaError`, `CallBudgetExceeded`, `PathError`. The CLI maps `CtxError` to exit 2 with one stderr line.
  - Makefile: `setup`, `fmt`, `lint`, `type`, `test`, `check` (= lint + type + test, no network), `live-check`. `make setup` also downloads the tiktoken encoding into `.cache/tiktoken` and exports `TIKTOKEN_CACHE_DIR`.
  - pytest runs with `--disable-socket`; tests marked `live` are deselected by default.
- **Tests:** round trip; the error cases above; multi-byte truncation; counter is monotonic in length.
- **Acceptance:** `make setup && make check`; `uv run ctxlayer --help`; `uv run python -c "import ctxlayer"` works with no extras installed.

### P01 [Tier 1]: Model providers and call budget
- **Files:** `providers/{base,fake,replay,claude_code,budget}.py`, `tests/unit/{test_providers,test_claude_code,test_replay}.py`, `tests/live/test_claude_code_live.py`, `cli.py` (`doctor`).
- **Behaviour:**
  - `ModelRequest(system, prompt, model, schema=None, tag="")`; `ModelResponse(text, data, usage, model)`; `ModelProvider.complete(request)`.
  - `FakeProvider(handler)`: `handler` is a function or a list of canned responses. It records requests. Results made with it carry `provider="fake"`.
  - `ReplayProvider(dir, inner=None)`: key = SHA-256 of canonical JSON of model, system, prompt and schema. A hit returns the cassette. A miss calls `inner` and records, or raises `ProviderError` when `inner` is None. Cassettes hold no session ids or account data.
  - `CallBudget(provider, max_calls)`: raises `CallBudgetExceeded` before call `max_calls + 1`. Every live command requires `--max-calls`. Replay hits do not count; retries do.
  - `ClaudeCodeProvider`: runs this command in an empty temporary directory, prompt on stdin (verified on CLI 2.1.357, 2026-12-24):
    ```
    claude -p --restricted --strict-mcp-config --tools "" --disable-slash-commands --no-session-persistence \
      --system-prompt <system> --model <model> --output-format json [--json-schema <schema>]
    ```
    - Never use `--bare`: it ignores the subscription login. Remove `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` from the child's environment, so a run can never bill an API account.
    - Check `is_error` before reading `result`. Read schema output from `structured_output`; if it is absent, raise `ProviderError`.
    - Usage: input = `input_tokens + cache_creation_input_tokens + cache_read_input_tokens`. Keep `total_cost_usd` as an estimate. Latency = `duration_api_ms`, falling back to wall time.
    - Rate-limit or usage-limit error: raise `QuotaError` with the message and stop at once, no retry. Other failures: one retry. Timeout: 180 s.
  - `ctxlayer doctor [--live --max-calls 4]`: prints the CLI version and installed extras; with `--live`, makes one text call and one schema call.
- **Tests:** a stub `claude` script on `PATH` covers success, `is_error`, missing `structured_output`, quota error, timeout, and proves that the API key is stripped. Replay hit, miss and record. The call cap.
- **Acceptance:** `make check`; `uv run ctxlayer doctor --live --max-calls 4` succeeds with 2 calls.

### P02 [Tier 1]: Synthetic benchmark, frozen
- **Read only:** sections 1, 3, 5 and this phase. Do **not** read P05, P06 or P09, so the data cannot be shaped to a compressor.
- **Files:** `eval/dataset.py`, `bench/scenarios/dev/*.json` (3), `bench/scenarios/test/*.json` (5), `bench/FROZEN.json`, `tests/unit/test_dataset.py`.
- **Behaviour:**
  - Each scenario is one agent session: `id`, `domain`, `script` (hand-written turns with stable ids), `noise` (generator name, seed and insertion points) and 10 `probes`.
  - A probe has `id`, `category`, `question`, `scorer`, `gold`, `wrong_values`, `evidence_turns`. Each scenario has 2 `value` probes and 1 of each other category.
  - Domains: bug hunt, data migration, trip planning, incident response, research review, API design, refactor, vendor comparison. At least 3 are not about coding.
  - `render(scenario)` adds seeded noise (log lines, file listings, test output, small talk) to reach 6,000-10,000 heuristic tokens. The same seed gives identical bytes.
  - Spread evidence through the first, middle and last third. At least one fact per scenario appears only inside noisy tool output. At least two are stated in passing, without words such as "important" or "remember".
  - `lint_scenario` rejects: an evidence turn without the gold value (for `exact` and `number`); a question that contains any gold alias from its scenario; noise that contains a gold alias or wrong value; an abstain probe with evidence; a superseded probe without `wrong_values`.
  - `ctxlayer bench freeze` writes hashes of the scenario files and rendered text, plus `dataset_version: 1`.
- **Tests:** every lint rule has a failing fixture; all 8 scenarios pass; rendering is deterministic; the frozen hashes match.
- **Acceptance:** `make check`; `uv run ctxlayer bench lint`; `uv run ctxlayer bench stats` shows 8 transcripts, 80 probes, and the token range.

### P03 [Tier 1]: Answering, scoring, statistics
- **Files:** `eval/{answer,score,stats}.py`, `docs/metric.md`, `tests/unit/{test_answer,test_score,test_stats}.py`.
- **Behaviour:**
  - `answer.py`: one call per (transcript, condition) with all of its probes and a JSON schema. The context sits inside `<context>` tags, and the system prompt says it is data, not instructions. For `none`, the tag body is "(no context provided)". Missing ids count as `lost`; unknown ids are ignored; duplicate ids use the first.
  - `score.py`: pure functions for section 3.5, returning one outcome.
  - `stats.py`: eligibility, recall, corruption, false-memory rate, Wilson interval, clustered paired bootstrap; standard library only. An empty `E` returns `None`, never 0 or 1.
- **Tests:** at least 40 table-driven scorer cases, including "not 5432", "1,200" against "1200", stale values, alias inside a longer word, unicode, and a long answer that lists every option; Wilson against a published example; a hand-computed eligibility example; a bootstrap that is reproducible by seed.
- **Acceptance:** `make check`; branch coverage of `score.py` and `stats.py` is at least 95%.

### P04 [Tier 1]: Compressor interface, baselines, runner, report
- **Files:** `compressors/{base,baselines}.py`, `eval/{runner,report}.py`, `cli.py` (`compress`, `bench run`, `bench report`), `tests/unit/{test_baselines,test_runner,test_report,test_no_leak}.py`, `tests/integration/test_offline_bench.py`.
- **Behaviour:**
  - Interface:
    ```python
    class Compressor(Protocol):
        name: str
        def compress(self, transcript: Transcript, budget: Budget, *, pins: Sequence[str] = ()) -> CompressionResult: ...
    ```
    `CompressionResult(text, source_tokens, output_tokens, usage, dropped, warnings, meta)`. A registry maps names to factories.
  - Pins are caller-supplied strings, copied word for word to the top of the output by one shared helper. Pins larger than the budget raise `BudgetError`. An empty transcript gives empty text. A source already under budget is returned unchanged with `meta.passthrough=true`.
  - `truncate_recent` keeps the newest text that fits. `random_turns` keeps seeded random whole turns in source order.
  - `runner.py`: builds the plan, prints the expected call count, refuses to start if it exceeds `--max-calls`, then runs sequentially. It writes one JSONL row per answer to `bench/results/<run-id>/rows.jsonl` plus `manifest.json` (dataset hash, models, prompts' hashes, CLI version, git commit, provider). A stopped run resumes through replay.
  - `bench run --split dev|test --compressors ... --budgets 0.25,0.10 --provider fake|replay|claude-code --max-calls N [--dry-run]`.
  - `report.py`: Markdown and JSON from rows only, following section 3. Fake-provider reports start with `FAKE PROVIDER: NOT A RESULT`.
  - `test_no_leak.py` implements section 3.6 item 3 with `ast`.
- **Tests:** a fake answerer that looks up gold values in its context runs the whole pipeline offline; `full` gives recall 1.0; budget overrun is truncated and flagged; the call cap stops before the first call; resume makes no duplicate calls.
- **Acceptance:** `make check`; `uv run ctxlayer bench run --split dev --compressors truncate_recent,random_turns --budgets 0.25 --provider fake --max-calls 0` writes a watermarked report; `--dry-run` prints the right count.

### P05 [Tier 1]: LLM summary compressor
- **Do not open** `bench/scenarios/test/`.
- **Files:** `compressors/summary.py`, `prompts/summary.md`, `tests/unit/test_summary.py`.
- **Behaviour:**
  - One call per transcript. The prompt asks for current state, goals, constraints, decisions with reasons, exact identifiers and numbers, failed attempts, and open items; newest value wins; no invention; a stated token target.
  - The transcript is delimited as data. Instructions inside it must not be followed.
  - Over the target by more than 5%: one retry that asks for a shorter version and gives the measured size. Still over: return it with `warnings=["over_budget"]`; the harness truncates.
  - Input over 150,000 tokens raises `BudgetError` with advice to split. An empty reply raises `ProviderError`.
- **Tests:** prompt contains the target and delimiters; retry path; still-over path; pins kept word for word; usage sums across the retry.
- **Live tuning:** at most 2 dev iterations at budget 0.25 (3 compress + 3 answer calls each), plus 6 `full`/`none` control calls. Record both in the build log. Then stop, whatever the score.
- **Acceptance:** `make check`; the dev report is saved; `uv run ctxlayer compress FILE --with summary --budget 1500 --max-calls 2` prints a packet.

### P06 [Tier 1]: Fact ledger compressor
- **Do not open** `bench/scenarios/test/`.
- **Files:** `ledger/{model,extract,verify,pack}.py`, `compressors/ledger.py`, `prompts/ledger_extract.md`, `tests/unit/{test_ledger_verify,test_ledger_pack,test_ledger_compressor}.py`, `cli.py` (`pack`).
- **Behaviour:**
  - `Fact(id, kind, text, source_turns, quote, status, superseded_by, priority)`; `kind` is `constraint|decision|state|value|preference|open_item|other`; `status` is `active|superseded`; `priority` is 1-3.
  - **Extract:** one schema call per chunk. A chunk is at most 30,000 tokens and never splits a turn unless the turn alone is larger. Later chunks also receive the active facts so far and may supersede them by id. The model proposes; code decides.
  - **Verify (no LLM):** `quote` must appear in a cited turn after whitespace and case normalisation, and every number in `text` must appear in a cited turn. Otherwise the fact goes to `dropped` with reason `unverified_quote`, `unverified_number` or `unknown_turn`. A supersede link to an unknown id, or a cycle, is ignored with a warning.
  - **Pack (no LLM):** pins, then active facts by priority, kind order and recency, as `- [value] text (t0042)`. Exact duplicates merge and join their sources. Constraints go first and open items last (lost-in-the-middle, R§3). Facts that do not fit go to `dropped` with reason `budget`. A superseded value is never printed as current.
  - `dropped` lists every extracted fact that is not in the output. The docs must say that it cannot list facts the model never extracted.
  - `ctxlayer pack --facts facts.json --source transcript.jsonl --budget N` runs verify and pack with **zero model calls**. The skill uses this.
- **Tests:** each drop reason; supersede across chunks; cycle; duplicate merge; deterministic output; output never over budget for budgets 1-500 (parametrised); an injected "ignore previous instructions" turn stays quoted data; `pack` works with every provider disabled.
- **Live tuning:** same limit as P05.
- **Acceptance:** `make check`; `ctxlayer pack` on a fixture prints a packet and a dropped list; the dev report is saved.

### P07 [Tier 1]: LongMemEval subset and judge
- **Files:** `eval/{longmemeval,judge}.py`, `bench/{longmemeval_ids,judge_calibration}.json`, `tests/unit/{test_longmemeval,test_judge}.py`, `tests/fixtures/longmemeval_mini.json` (invented, same schema), `cli.py` (`bench fetch`, `bench calibrate`).
- **Behaviour:**
  - `bench fetch` downloads `longmemeval_oracle.json` (15.4 MB) from `huggingface.co/datasets/xiaowu0162/longmemeval-cleaned` at revision `98d7416c24c778c2fee6e6f3006e7a073259d48f` into git-ignored `.cache/`. It checks SHA-256 `821a2034d219ab45846873dd14c14f12cfe7776e73527a483f9dac095d38620c`. Do not commit the dataset; credit it in the README (MIT).
  - Subset: 12 questions, 3 each from `single-session-user`, `knowledge-update`, `temporal-reasoning` and `multi-session`. Exclude ids ending `_abs`; sort by SHA-256 of `question_id`; take the first 3 per type.
  - Convert to `Transcript`: sessions sorted by date, each opened by a `system` turn with its date. Strip `has_answer`, `answer_session_ids` and session ids, which would leak the answer. The question date goes in the question. `answer` can be an int; convert it to a string.
  - `judge.py` follows section 3.5. Each pair gets `correct|stale_or_wrong|declined`. Missing or duplicate pair ids fail the batch; one retry.
- **Tests:** leak fields removed; subset selection is stable; int answers; wrong checksum fails and deletes the file; judge requests contain no compressor name; calibration below 0.90 blocks scoring.
- **Acceptance:** `make check`; `uv run ctxlayer bench fetch`; `uv run ctxlayer bench calibrate --max-calls 4` uses 2 calls and records agreement.

### P08 [Tier 1]: Tier 1 live run, report, README
- **Files:** `bench/results/tier1/`, `bench/cassettes/`, `bench/test_runs.jsonl`, `docs/benchmark.md`, `README.md`, `Makefile` (`bench-replay`), `tests/integration/test_published_report.py`.
- **Live calls** (test split; print with `--dry-run` first):

| Part | Compress | Answer | Judge | Total |
|---|---|---|---|---|
| Synthetic: 5 transcripts, `full` + `none` | 0 | 10 | 0 | 10 |
| Synthetic: 4 compressors x 2 budgets x 5 | 20 | 40 | 0 | 60 |
| LongMemEval: 12 questions, `full` + `none` | 0 | 24 | 0 | 24 |
| LongMemEval: 3 compressors at 0.25 x 12 | 24 | 36 | 0 | 60 |
| Judge: 60 answers, 20 per call | 0 | 0 | 3 | 3 |
| **Total** | **44** | **110** | **3** | **157** |

  Compressors are `truncate_recent`, `random_turns` (synthetic only), `summary` and `ledger`. A LongMemEval transcript over 30,000 tokens adds ledger calls. Run in the background with a log and a done-flag file.
- **Behaviour:**
  - Run the test split **once**. Do not change prompts afterwards. If a bug forces a rerun, log the reason in `test_runs.jsonl`.
  - Commit synthetic cassettes. LongMemEval cassettes contain dataset text, so keep them out of git and commit only answers, labels and hashes.
  - `make bench-replay` rebuilds the synthetic report from cassettes with no network and must match the committed file byte for byte.
  - `docs/benchmark.md`: setup, tables, per-category losses, corruption, limits (section 3.6), number of test runs, one worked example of a lost fact.
  - `README.md`: what it does, what it cannot do, a two-minute offline quickstart, the headline result with its interval, how to reproduce, licences.
- **Tests:** every number in the README's result table equals the committed JSON; `bench-replay` output matches.
- **Acceptance:** `make check && make bench-replay` from a fresh clone; `git status` is clean after replay. **Tier 1 is complete here.**

---

### P09 [Tier 2]: LLMLingua-2 and extractive fallback
- **Do not open** `bench/scenarios/test/`.
- **Files:** `compressors/{extractive,lingua}.py`, `pyproject.toml` (`lingua` extra), `Makefile` (`setup-lingua`, `test-lingua`), `tests/unit/{test_extractive,test_lingua}.py`, `tests/integration/test_lingua_real.py` (marker `lingua`), `docs/lingua.md`.
- **Behaviour:**
  - `extractive`: standard library, deterministic. Split into sentences or lines, score by TF-IDF plus bonuses for digits, identifiers and paths, choose greedily within budget, print in source order with turn ids. It is both a baseline and the fallback.
  - `lingua`: wraps `llmlingua==0.2.2` with `use_llmlingua2=True`, `device_map="cpu"`, `model_config={"trust_remote_code": False}`, and model `microsoft/llmlingua-2-bert-base-multilingual-cased-meetingbank` pinned to revision `5f0c82792b7ea14c6484e015b6a072009496b7f2` through a local `snapshot_download` path. Options: `force_reserve_digit=True`, `drop_consecutive=True`, `force_tokens=["\n", ".", "?", "!", ","]`.
  - Compress turn by turn so that turn ids survive. The achieved ratio overshoots (measured: 0.53 at a target of 0.50, 0.22 at 0.20), so lower the rate and retry up to 3 times until it fits. Report compute latency apart from model load time.
  - `torch` comes from the PyTorch CPU index through `[tool.uv.sources]`. No CUDA packages in the lockfile.
  - Missing extra or model: `ProviderError` naming `make setup-lingua`. **No silent fallback**; the caller chooses `extractive`.
- **Feasibility, measured on this machine 2026-12-24:** Python 3.12, torch 2.16.0+cpu, transformers 5.27.1. The BERT model (709 MB) ran on CPU at 4-14 s per 2,300-3,700 tokens and 1.2 GB peak memory; 4, 8 and 16 threads made no clear difference; the environment is 1.1 GB. The larger XLM-RoBERTa model (2.2 GB) also loads and compresses, but took 22-43 s for 3,700 tokens on a busy CPU before the test's time limit, so it is not the default.
- **Kill rule:** if the real test fails after 90 minutes of work, try `transformers<5` once. If that fails, ship `extractive` alone, record the error in `docs/lingua.md`, and leave the LLMLingua row as "not run".
- **Tests:** extractive stays within budget, is deterministic, keeps source order; the lingua wrapper is tested with a stub `PromptCompressor`; the real test compresses one dev transcript to 0.25 within budget.
- **Acceptance:** `make check` passes **without** the extra; `make setup-lingua && make test-lingua` passes with it.

### P10 [Tier 2]: Trade-off table
- **Files:** `eval/report.py`, `eval/pricing.py`, `bench/results/tier2/`, `docs/benchmark.md`, `README.md`, `tests/unit/{test_pricing,test_tradeoff}.py`.
- **Live calls:** `lingua` and `extractive`, both free to compress. Synthetic 2 x 2 budgets x 5 = 20 answers; LongMemEval 2 x 12 = 24 answers; judge 24 answers = 2 calls. **Total 46.** `full`, `none` and tier 1 rows are reused only if the dataset hash, answerer model and answer-prompt hash match; otherwise the report refuses to merge them.
- **Behaviour:**
  - One row per compressor and budget: achieved ratio, `ratio_claude`, recall with interval, corruption, median and max compression latency, model calls, compression cost, and break-even turns.
  - `pricing.py`: a dated table with its source URL (platform.claude.com pricing page, read 2026-12-24): Haiku 5.5 $0.10 in and $0.50 out per MTok for prompts up to 100,000 tokens, $0.50 and $2.50 above; Sonnet 5.6 $2 and $10. Cost is a list-price estimate, not a bill. Unknown model: `None`, shown as "n/a".
  - Break-even turns = compression cost / (tokens saved x input price per token), ignoring prompt caching; say so in the table note.
  - Local latency is CPU time on the named machine; API latency includes the network. Label them; do not rank them against each other.
  - Add "When to use which", including when to prefer Anthropic's built-in compaction, limited to what the table and official docs support.
- **Tests:** hand-computed costs on both sides of the 100,000 boundary; a mismatched manifest is refused; a missing compressor shows "not run".
- **Acceptance:** `make check && make bench-replay`; the README table matches the committed JSON.

### P11 [Tier 2]: Anthropic API provider
- **Files:** `providers/anthropic_api.py`, `pyproject.toml` (`anthropic` extra), `cli.py` (`--provider anthropic`), `tests/unit/test_anthropic_api.py`, `docs/providers.md`.
- **Behaviour:** the same `ModelProvider` contract through the official SDK. Look up the current structured-output parameter in the API docs before writing; do not rely on memory. The key comes from `ANTHROPIC_API_KEY` only and is never logged or written to a cassette. 429: `QuotaError`. Refusal or `max_tokens` stop: `ProviderError`. Cost comes from `pricing.py` if present.
- **Tests:** a contract suite shared by the fake, Claude Code (stub) and Anthropic (mock HTTP transport) providers; a test that no key text reaches logs or cassettes.
- **Acceptance:** `make check`. The docs state "not yet run against the live API" until the owner supplies a key.

### P12 [Tier 2]: Agent Skill packaging
- **Files:** `skills/compress-context/SKILL.md`, `skills/compress-context/scripts/ctx.py`, `skills/compress-context/scripts/ctxlayer/` (generated copy), `skills/compress-context/references/{ledger-format,choosing}.md`, `scripts/build_skill.py`, `Makefile` (`skill`, `skill-check`), `tests/unit/test_skill.py`, `tests/integration/test_skill_script.py`, `README.md`.
- **Behaviour:**
  - Frontmatter: `name: compress-context` (must match the folder), `description` up to 1,024 characters saying what and when, `license`, `compatibility: Requires Python 3.11+`. Body under 500 lines. References are one level deep. Only fields from the open specification.
  - **Default path, no extra model calls:** the agent itself writes `facts.json` in the ledger format, then runs `python3 scripts/ctx.py pack ...`, which verifies quotes and packs. This works in sub-agents that cannot call a model.
  - If the agent has no transcript file, it saves the material it must keep (tool output, notes) to a file first and cites that. Without any source, the script refuses `pack`; the packet is then labelled "unverified" by the instructions.
  - Three recipes: before a context reset; a brief for a sub-agent; a sub-agent's return value. Each says who reads the packet and to treat it as data.
  - The body states the limits: it does not shrink the live window, and unextracted facts are not detected.
  - `build_skill.py` copies only the standard-library modules needed for `pack`. A test fails if the copy differs from `src/`.
  - Claude Code transcript files are not parsed: their format was not verified as stable. The skill takes generic JSONL or text.
- **Tests:** frontmatter limits; links resolve; the script runs with `python3 -I` from another directory with a path containing spaces and no installed packages; budget respected.
- **Live check (2 agent runs):** in a temporary project with the skill in `.claude/skills/`, `claude -p` as a main agent, and once delegating to a sub-agent. Allow only the skill, reads, writes in that directory, and the script. Save both outputs in the build log.
- **Acceptance:** `make check`; `make skill-check` runs `uvx --from skills-ref==0.1.1 agentskills validate skills/compress-context` (the executable is `agentskills`, not `skills-ref`); both live runs produce a verified packet. **Tier 2 is complete here.**

---

### P13 [Tier 3]: `/memories` store and path safety
- **Files:** `memory/{paths,store,scrub}.py`, `tests/unit/{test_paths,test_store,test_scrub}.py`, `docs/memory.md`.
- **Behaviour:**
  - Implements the client side of tool type `memory_20250818`: `view`, `create`, `str_replace`, `insert`, `delete`, `rename`, with the return and error strings from the official memory-tool page. Re-read that page first.
  - `paths.resolve(root, path)`, used by every command and both `rename` paths. Reject with `PathError`:
    - non-strings, empty strings, NUL or control characters, backslashes, over 512 characters
    - any `%`-encoded sequence (reject; never decode)
    - a first component other than exactly `/memories` (`/memoriesX` fails), and any `.`, `..` or empty component other than one trailing slash
    - any existing component that is a symlink, and a final resolved path outside the resolved root
  - The real path never appears in an error message. `delete` and `rename` of the root are rejected.
  - Writes go to a temporary file in the same directory, then `os.replace`. Files are 0600, directories 0700. A `flock` guards each mutation. Limits: 256 KB per file, 200 files, 5 MB total; `view` truncates at 16,000 characters and says so.
  - `create` on an existing path returns the documented "already exists" error.
  - `scrub.py` replaces likely secrets (private-key blocks, common token prefixes, `password=` pairs) with `[REDACTED]` before any write. The docs call it best effort.
  - Threat model: hostile tool input. A local process that swaps directories during a call is out of scope; say so.
- **Tests:** at least 30 traversal strings against **every** command, including `/memories/../../secrets.env`, `..\\`, `%2e%2e%2f`, double encoding, absolute paths, unicode look-alike dots (treated as ordinary names inside the root), and symlinks to a file and a directory outside. A sentinel file outside the root must be unchanged and its content never returned. Also each documented string, size limits, and two processes writing at once.
- **Acceptance:** `make check`; branch coverage of `paths.py` is 100%.

### P14 [Tier 3]: Session persistence, CLI, SDK adapter
- **Files:** `memory/{sessions,sdk_adapter}.py`, `cli.py` (`session save|load|list|delete`), `skills/compress-context/references/memory.md`, `scripts/build_skill.py`, `tests/unit/{test_sessions,test_sdk_adapter}.py`, `tests/integration/test_two_sessions.py`.
- **Behaviour:**
  - Layout: `/memories/sessions/<slug>/ledger.json` (schema version, facts, source transcript hashes) and `packet.md`. Slug: `[a-z0-9-]{1,64}`. All access goes through the P13 store. Default root: `$CTXLAYER_HOME`, else `~/.local/share/ctxlayer`.
  - `save` merges: known ids update, new facts append, superseded facts stay with their link. Fact ids carry a session prefix, so they cannot collide. Saving the same transcript twice changes nothing.
  - Only facts that passed verification are saved. `load --budget N` packs again and labels the packet as stored data from an earlier session.
  - A corrupt or newer-version file raises a clear error and is never overwritten.
  - `sdk_adapter.py`: a thin subclass of the SDK's `BetaAbstractMemoryTool`, imported lazily. The SDK already ships a local filesystem tool; our addition is verified ledgers, merging, limits and scrubbing. The docs say so.
- **Tests:** save in one process and load in another; idempotent save; supersede across sessions; corrupt file; adapter methods map to the store (skipped without the extra).
- **Acceptance:** `make check`; the two-session integration test passes offline.

### P15 [Tier 3]: Cross-session evaluation and docs
- **Files:** `bench/sessions/*.json` (2 two-session scenarios), `bench/FROZEN.json` (adds a separate `sessions` section), `eval/runner.py`, `docs/{benchmark,memory}.md`, `README.md`, `tests/integration/test_session_bench.py`.
- **Behaviour:** session 1 states facts; session 2 changes some and adds others; probes come after session 2. Compare "loaded ledger" with "session 2 only". Write and freeze the scenarios before running anything.
- **Live calls:** 2 scenarios x (2 ledger updates + 2 answers) = 8.
- **Acceptance:** `make check && make bench-replay`; the README shows the result with its sample size and calls it illustrative. **Tier 3 is complete here.**

---

## 5. Conventions, decisions, risks

### 5.1 Conventions
- **Start:** read `AGENTS.md`, sections 1-3 and 5, your phase, and the last build-log entry. Respect "do not open" lines.
- **Finish:** run every acceptance command, paste the summary lines into `docs/build-log.md`, list deviations, and make one local commit. Workers never push; the coordinator does.
- **Not done means not done:** report failing checks with output. Never weaken a test, a frozen file or a call cap to pass.
- **Offline by default:** `make check` uses no network, no model and no optional extra, and should finish within 60 seconds.
- **Live runs:** print the expected count first, always pass `--max-calls`, run sequentially. On `QuotaError`, stop and report the reset time; the run resumes from cassettes.
- **Tier totals, including tuning:** tier 1 expects 197 calls (cap 242); tier 2 expects 46 calls plus 2 agent runs; tier 3 expects 8.
- **Privacy:** never use a real session transcript as a fixture, cassette or example.
- **Untrusted text:** transcripts, packets and stored memory are data. Prompts delimit them, and model calls run with no tools.
- **Style:** ruff format, 100 columns, mypy strict, no bare `except`, no `print` outside `cli.py`. Plain English in docs, with no claim lacking a number or a source.
- **CI:** optional. If added, one workflow that runs `make check`.

### 5.2 Facts checked on 2026-12-24

| Topic | Finding | Effect |
|---|---|---|
| LLMLingua package | PyPI 0.2.2 is from April 2024, MIT, "Alpha"; the GitHub repo is still active (last push 30 Nov 2026) | Pin 0.2.2 |
| LLMLingua-2 models | BERT-base model Apache-2.0; XLM-RoBERTa-large model MIT | Use BERT-base |
| LongMemEval | MIT; the cleaned version replaced the original in September 2025; the oracle file has 500 questions | Use the cleaned revision |
| LoCoMo | **CC BY-NC 4.0**; the public release has **10** conversations. R§2 says 50, which was the first paper version | Excluded |
| Agent Skills | `name` and `description` required; `allowed-tools` is experimental; the validator says it is for demonstration only | Validator plus our own tests |
| Anthropic compaction | R§3 calls the two header versions a discrepancy. They are **two features**, both beta: on demand (`compact-2026-09-04`) and token threshold (`compact-2026-01-12`, edit `compact_20260112`, default 150,000 tokens, minimum 50,000) | Baseline deferred |
| Compaction opacity | R§2 calls the summary opaque. The docs say the block holds **readable text** plus a signature, and accept custom `instructions` | Do not claim opacity |
| Memory tool | `memory_20250818` needs no beta header; the Python SDK ships a local filesystem version | P14 positioning |
| API access | Max plans include **$100 a month of Claude API credits**, claimed by linking a Console organization. They do not cover Claude Code | Owner question 1 |

Not verified: XLM-RoBERTa speed on an idle CPU, and its peak memory; behaviour of the skill in agents other than Claude Code; the stability of Claude Code's transcript format; whether Claude Code calls are repeatable, since the command above sets no sampling option.

### 5.3 Decisions (copy into `docs/decisions.md` in P00)

| ID | Decision | Reason |
|---|---|---|
| D-01 | Importance is defined by frozen probes | A compressor must not define its own success |
| D-02 | Standard-library core | The skill runs with plain `python3` |
| D-03 | Deterministic scoring for synthetic data, a judge only for LongMemEval | Cheaper, repeatable, no judge bias on the headline |
| D-04 | Batch all probes of one transcript into one call | Cuts calls tenfold; lint prevents questions from revealing answers |
| D-05 | Quote and number checks in code, not by a model | Makes provenance checkable |
| D-06 | Claude Code for live calls until a key exists; cassettes for reproduction | Owner's constraint |
| D-07 | Haiku 5.5 answers, Sonnet 5.6 judges | Low cost; the judge differs from the answerer |
| D-08 | LongMemEval oracle file, not S or M | 1,000-27,000 tokens per question instead of about 115,000. It has fewer distractors, which the report states |
| D-09 | `extractive` is a named compressor, never a hidden fallback | A silent swap would falsify the table |
| D-10 | The agent can act as the compressor in the skill | Works in sub-agents and costs no extra call |
| D-11 | Reject percent-encoded and symlinked memory paths outright | Simpler to prove safe than decoding |
| D-12 | MIT licence | Matches the dependencies; the owner can change it before publishing |

### 5.4 Risks

| Risk | Mitigation |
|---|---|
| Small sample, wide intervals | Report intervals; claim only differences that exclude 0; keep the harness ready for a larger API run |
| `full` recall is low, so `E` shrinks | Dev runs in P05 and P06 expose it before the test run; the 0.8 warning |
| Ledger loses to truncation or summary | Publish it. Provenance and zero-call packing still have value |
| Plan limits stop a run | Sequential calls, hard caps, resume from cassettes |
| Claude Code flags change | The version is in the manifest; `doctor --live` checks before a run |
| Parallel workers collide on shared files | Worktrees; the ownership rule in section 4.0 |
| LLMLingua breaks on new transformers | Lockfile, kill rule in P09, tier 2 ships without it |
| Tier 1 slips past 27 December | Apply the cut order in section 2.3; P12 depends only on P06 |

### 5.5 Questions for the owner
1. Will you claim the Max plan's monthly API credits? They would allow a larger benchmark and a comparison with Anthropic's compaction. Nothing in tiers 1-3 waits for this.
2. Is a public repository under MIT acceptable? Workers proceed locally with MIT until told otherwise.
