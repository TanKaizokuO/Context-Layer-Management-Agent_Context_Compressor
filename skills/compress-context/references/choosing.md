# Choosing a source and a budget

## Whether to pack at all

- If the material already fits where it is going, pass it unchanged.
- If the reader needs long code or a long log word for word, pass the file path. A packet holds
  single statements.
- If the reader must know that nothing was left out, a packet cannot promise that.

## Source format

| You have | Use |
|---|---|
| A transcript as turns | `.jsonl`, so that each fact names the turn it came from |
| Several pieces of saved material | `.jsonl`, one line per piece, with an `id` that says what it is, such as `test-run` |
| One log or note | Plain text; every fact cites `t0001` |

With separate turns the check is tighter: a quote and its numbers must be in the turns the fact
cites, not merely somewhere in the file.

## Budget

A packet line costs roughly its length in bytes divided by 4. Pick the room the reader can spare,
pack, and read the `budget` lines on standard error. If a priority 1 fact was dropped, raise the
budget or shorten the facts. If much room is left, add the facts you held back.

## What has been measured

The `ctxlayer` project benchmarks a ledger compressor that asks a model to extract the facts. It
has not scored facts written by the agent itself, which is what this skill does, so no recall
figure applies to these packets.
