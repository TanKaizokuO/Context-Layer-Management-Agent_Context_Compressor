# Trade-off table

## Synthetic transcripts

43 of 50 questions are eligible. Model: claude-haiku-5-5. Live runs on this split, all compressors: 2 (started 3 times). The count in the tier 1 report, 1, holds only the runs without `extractive` or `lingua`.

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

## LongMemEval subset

10 of 12 questions are eligible. Model: claude-haiku-5-5. Live runs on this split, all compressors: 2 (started 2 times). The count in the tier 1 report, 1, holds only the runs without `extractive` or `lingua`.

| Condition | Size / source | ratio_claude | Fact recall (95% Wilson) | Corruption | Local latency, median / max (s) | API latency, median / max (s) | Model calls | Compression cost per transcript (USD) | Break-even turns |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| truncate_recent@0.25 | 0.25 | 0.25 | 0.10 [0.02, 0.40] | 0.00 | n/a | - | 0 | 0.0000 | 0.0 |
| summary@0.25 | 0.13 | 0.13 | 0.90 [0.60, 0.98] | 0.10 | - | 7.55 / 12.48 | 12 | 0.0018 | 3.8 |
| ledger@0.25 | 0.10 | 0.09 | 0.70 [0.40, 0.89] | 0.10 | - | 15.34 / 27.14 | 12 | 0.0029 | 6.0 |
| extractive@0.25 | 0.25 | 0.25 | 0.40 [0.17, 0.69] | 0.00 | 0.02 / 0.14 | - | 0 | 0.0000 | 0.0 |
| lingua@0.25 | 0.24 | 0.25 | 0.60 [0.31, 0.83] | 0.00 | 69.74 / 225.21 | - | 0 | 0.0000 | 0.0 |

## How to read it

- Cost is an estimate from the list prices (https://platform.claude.com/docs/en/about-claude/pricing, read 2026-12-24), not a bill. `n/a`: the model is not in the price table.
- Break-even turns = compression cost / (tokens saved x input price per token): the number of later requests that must send the packet instead of the source before compressing has paid for itself. It ignores prompt caching. Cached input is cheaper, so with caching the real break-even comes later. 0.0: compressing cost nothing. `n/a`: a price is unknown or nothing was saved.
- Local latency is elapsed compute time on the machine that ran the benchmark, without model loading. API latency includes the network. The two are not comparable. `n/a`: not timed.
- Sizes and saved tokens are benchmark token counts, a proxy for Claude's tokenizer.
