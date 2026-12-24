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

<!-- result: headline -->

Fact recall is the share of the eligible facts that are still answered correctly. A fact is
eligible if it is answered correctly with the full transcript and not without it, so `full` is 1
and `none` is 0 by construction. Corruption is the share answered with a wrong or outdated value,
which is worse than a missing one. The number after `@` is the budget as a fraction of the
source. The baselines are `truncate_recent` (keep the end) and `random_turns` (keep random turns).
Where the interval of a difference includes 0, there is no measurable difference.

### Synthetic transcripts

5 test transcripts with 10 questions each, scored by code.

<!-- result: synthetic-table -->

### LongMemEval subset

12 questions written by other people, scored by an LLM judge.

<!-- result: longmemeval-table -->

### How far to trust this

The samples are small, so the intervals are wide. An LLM wrote the synthetic transcripts, and the
same model family compresses and answers. [docs/benchmark.md](docs/benchmark.md) has the setup,
the losses per category, a lost fact in full and all the limits.
[docs/metric.md](docs/metric.md) defines every number.

## Reproduce

```sh
make check          # lint, types and tests; no network, no model
make bench-replay   # rebuild the synthetic report from recorded replies, compare every byte
```

The recorded model replies for the synthetic data are in `bench/cassettes/`, so the scores can be
checked without a model. The LongMemEval replies quote the dataset and are not in the repository;
its answers and labels are, in `bench/results/tier1/longmemeval/`. The commands for a live run are
in [docs/benchmark.md](docs/benchmark.md#run-it-live).

## More

- [skills/compress-context](skills/compress-context/SKILL.md): the ledger's checks as an Agent
  Skill. The agent writes the facts, so it needs no extra model call.
- [docs/providers.md](docs/providers.md): where model calls go.
- [docs/lingua.md](docs/lingua.md): the optional LLMLingua-2 compressor, not in the tables above.
- [docs/decisions.md](docs/decisions.md): design decisions and their reasons.

## What I'd do next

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
