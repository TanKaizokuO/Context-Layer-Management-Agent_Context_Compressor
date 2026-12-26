# Context Layer Management

`ctxlayer` compresses an agent's transcript to a token budget, and measures which facts survived.

- **Compress.** An LLM summary, or a **fact ledger**: a model proposes facts, and code keeps only
  those whose quote and numbers it finds in the cited turns.
- **Measure.** The same questions are asked with the full transcript, with none, and with each
  compressed version. The score is the share of facts still answered correctly at a fixed budget,
  next to simple baselines at the same budget.

The result of compressing is a **packet**: a short text to use after a context reset, in a
sub-agent's prompt, or as a sub-agent's return value.

## What it cannot do

- It does not keep every fact. Compression loses some, and the tables below say how many.
- It cannot shrink the live context window of the agent that runs it. A packet helps only where it
  replaces longer text.
- The ledger lists the facts it dropped. It cannot list a fact the model never extracted.
- The ledger checks that a quote and the numbers are in the source, not that the sentence built on
  them means the same.

## Quickstart

About two minutes, with no model and no account. `make setup` needs [uv](https://docs.astral.sh/uv/)
and the network; the rest runs offline.

```sh
make setup

cat > /tmp/session.jsonl <<'EOF'
{"role": "user", "content": "Invoices must stay in EUR. The staging port is 6431."}
{"role": "tool", "content": "migration 14 applied, 2210 rows moved"}
{"role": "user", "content": "Change of plan: the staging port is 6502."}
EOF

cat > /tmp/facts.json <<'EOF'
{"facts": [
  {"id": "f1", "kind": "constraint", "text": "Invoices must stay in EUR",
   "source_turns": ["t0001"], "quote": "Invoices must stay in EUR"},
  {"id": "f2", "kind": "value", "text": "The staging port is 6431",
   "source_turns": ["t0001"], "quote": "The staging port is 6431",
   "status": "superseded", "superseded_by": "f3"},
  {"id": "f3", "kind": "value", "text": "The staging port is 6502",
   "source_turns": ["t0003"], "quote": "the staging port is 6502"}
]}
EOF

uv run ctxlayer pack --facts /tmp/facts.json --source /tmp/session.jsonl --budget 60
```

The packet names the turn behind each fact and leaves out the replaced port:

```
- [constraint] Invoices must stay in EUR (t0001)
- [value] The staging port is 6502 (t0003)
```

To let a model write the facts or a summary, install the `claude` command line tool and log in.
`--max-calls` is a hard cap on model calls:

```sh
uv run ctxlayer compress session.jsonl --with ledger --budget 1500 --max-calls 2
uv run ctxlayer compress session.jsonl --with summary --budget 1500 --max-calls 2
```

## Results

**The one-call `summary` beat our `ledger` on both sets.** Fact recall at a budget of 0.25:

| Set | `summary` | `ledger` | `truncate_recent` |
|---|---|---|---|
| Synthetic transcripts | 0.95 | 0.84 | 0.23 |
| LongMemEval subset | 0.90 | 0.70 | 0.10 |

On the development transcripts the ledger had been ahead (0.96 against 0.92). That lead did not
hold. The reports give no interval for `summary` minus `ledger`, so we do not claim that the
difference is significant.

Fact recall is the share of the eligible facts that are still answered correctly. A fact is
eligible if it is answered correctly with the full transcript and not without it, so `full` is 1
and `none` is 0 by construction. Corruption is the share answered with a wrong or outdated value,
which is worse than a missing one. The number after `@` is the budget as a fraction of the
source. The baselines are `truncate_recent` (keep the end) and `random_turns` (keep random turns).
Where the interval of a difference includes 0, there is no measurable difference.

### Synthetic transcripts

5 test transcripts with 10 questions each, scored by code.

43 of the 50 questions are eligible.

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

`ledger@0.25` and `ledger@0.1` are the same packets, because the ledger fitted under the smaller
budget. `summary@0.1` scoring above `summary@0.25` is within noise.

### LongMemEval subset

12 questions written by other people, scored by an LLM judge.

10 of the 12 questions are eligible.

| Condition | Fact recall (95% Wilson) | Minus truncate_recent (95% bootstrap) | Corruption | False memory | Raw accuracy | Size / source | Over budget |
|---|---|---|---|---|---|---|---|
| full | 1.00 [0.72, 1.00] | - | 0.00 | n/a | 0.83 | 1.00 | 0 |
| none | 0.00 [0.00, 0.28] | - | 0.00 | n/a | 0.00 | 0.00 | 0 |
| truncate_recent@0.25 | 0.10 [0.02, 0.40] | - | 0.00 | n/a | 0.08 | 0.25 | 0 |
| summary@0.25 | 0.90 [0.60, 0.98] | +0.80 [+0.50, +1.00] | 0.10 | n/a | 0.75 | 0.13 | 0 |
| ledger@0.25 | 0.70 [0.40, 0.89] | +0.60 [+0.30, +0.90] | 0.10 | n/a | 0.58 | 0.10 | 0 |

### How far to trust this

The samples are small, so the intervals are wide. An LLM wrote the synthetic transcripts, and the
same model family compresses and answers. Most tokens of the synthetic transcripts are bulky tool
output, so their scores mainly measure leaving it out, not how well a long conversation is
compressed (keeping random turns alone scored 0.70 and 0.79).
[docs/benchmark.md](docs/benchmark.md) has the setup, the losses per category, a lost fact in full
and all the limits. [docs/metric.md](docs/metric.md) defines every number.

## Trade-off

What each compressor costs and takes, next to what it keeps. This adds two compressors that call
no model: `extractive` (standard library) and `lingua` (LLMLingua-2 on the CPU). They were added
after the tables above were published, so running them is a further use of the test data:
[docs/benchmark.md](docs/benchmark.md#test-runs) counts every run.

Cost is a list-price estimate, not a bill. Break-even turns is the number of later requests that
must send the packet instead of the source to repay compressing; it ignores prompt caching. Local
and API latency are not comparable. `not run` means there is no result.

Synthetic transcripts:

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

LongMemEval subset:

| Condition | Size / source | ratio_claude | Fact recall (95% Wilson) | Corruption | Local latency, median / max (s) | API latency, median / max (s) | Model calls | Compression cost per transcript (USD) | Break-even turns |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| truncate_recent@0.25 | 0.25 | 0.25 | 0.10 [0.02, 0.40] | 0.00 | n/a | - | 0 | 0.0000 | 0.0 |
| summary@0.25 | 0.13 | 0.13 | 0.90 [0.60, 0.98] | 0.10 | - | 7.55 / 12.48 | 12 | 0.0018 | 3.8 |
| ledger@0.25 | 0.10 | 0.09 | 0.70 [0.40, 0.89] | 0.10 | - | 15.34 / 27.14 | 12 | 0.0029 | 6.0 |
| extractive@0.25 | 0.25 | 0.25 | 0.40 [0.17, 0.69] | 0.00 | 0.02 / 0.14 | - | 0 | 0.0000 | 0.0 |
| lingua@0.25 | 0.24 | 0.25 | 0.60 [0.31, 0.83] | 0.00 | 69.74 / 225.21 | - | 0 | 0.0000 | 0.0 |

Which one to use: see [When to use which](docs/benchmark.md#when-to-use-which).

## Use it as an agent skill

[skills/compress-context](skills/compress-context/SKILL.md) is the ledger's checks as an Agent
Skill. Copy the folder into your project:

```sh
mkdir -p your-project/.claude/skills
cp -r skills/compress-context your-project/.claude/skills/
```

It needs Python 3.11+. The agent writes the facts itself, and the script checks and packs them with
no model call of its own. The tables above do not measure the skill. Its limits:

- It does not shrink the agent's live context window.
- A fact the agent did not write down is not detected.
- It checks the quote and the numbers, not that the sentence means what the source says.
- Facts checked against the agent's own notes are not checked against the original.
- It does not parse Claude Code's own session files.

`make skill` rebuilds the skill's copy of the code from `src/`.

## Keep facts across sessions

```sh
uv run ctxlayer session save my-task --facts facts.json --source session.jsonl
uv run ctxlayer session load my-task --budget 500
```

`save` keeps only the facts that pass the checks above and merges them into what is there;
`load` packs them again inside a block that marks them as stored data. No model is called. The
quotes are checked when a fact is saved, not when it is loaded, and anyone who can write to the
folder can change it. Details are in [docs/memory.md](docs/memory.md).

A small test of whether it helps later, **illustrative only**: 2 scenarios of two sessions each,
34 questions asked after the second, one run, `claude-haiku-5-5`.

| Questions about facts | Loaded ledger | Session 2 text only |
|---|---|---|
| Stated only in session 1 | 10/10 | 0/10 |
| Changed in session 2 | 7/10 | 10/10 |
| Stated only in session 2 | 10/10 | 10/10 |
| Never stated | 4/4 | 4/4 |
| All stated facts | 27/30 | 20/30 |

The first row is fixed by the design: session 2 does not hold those facts. On facts that changed,
the ledger did worse. In all 3 misses the model had proposed the new value but also quoted the old
one in it, the ledger's number check dropped it, and the old fact stayed. What the test does not
show is in [docs/benchmark.md](docs/benchmark.md#cross-session-evaluation).

## Reproduce

```sh
make check          # lint, types and tests; no network, no model
make bench-replay   # rebuild the published reports from recorded replies, compare every byte
```

The recorded model replies for the synthetic and cross-session data are in `bench/cassettes/`, so
those scores can be checked without a model. The LongMemEval replies quote the dataset and are not in the repository;
its answers and labels are, in `bench/results/tier1/longmemeval/`. The commands for a live run are
in [docs/benchmark.md](docs/benchmark.md#run-it-live).

## More

- [docs/providers.md](docs/providers.md): where model calls go.
- [docs/lingua.md](docs/lingua.md): the optional LLMLingua-2 compressor, not in the tier 1 tables.
- [docs/decisions.md](docs/decisions.md): design decisions and their reasons.
- [docs/memory.md](docs/memory.md): the `/memories` store and its path checks, ledgers kept
  across sessions, and the adapter for the Python SDK's memory tool.

## What I'd do next

- Keep a fact that names the value it replaces: the number check now drops it (see the
  cross-session test).
- An MCP server around the compressors.
- Compression guidelines learned from failures, as in ACON.
- A hybrid: the ledger, plus LLMLingua on tool output.
- A comparison with Anthropic's server-side compaction, which needs an API key.
- Models from other vendors, the larger LongMemEval files (S and M) and LongMemEval-V2.
- LoCoMo, if its non-commercial licence allows the use.
- A dashboard.

## Licences and credits

- This repository: [MIT](LICENSE).
- [LongMemEval](https://github.com/xiaowu0162/LongMemEval) (MIT): `ctxlayer bench fetch` downloads
  its [cleaned oracle file](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned) for a
  12-question subset. The dataset is not redistributed here.
