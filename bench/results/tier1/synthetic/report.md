# Benchmark report

- Split: test (5 transcripts, 50 probes)
- Answerer model: claude-haiku-5-5
- Eligible set E: 43 of 50 probes (|E|/N = 0.86)
- Live test-split runs: 1 (started 2 times)

## Results

| Condition | Fact recall (95% Wilson) | Minus truncate_recent (95% bootstrap) | Corruption | False memory | Raw accuracy | Size / source | Over budget |
| --- | --- | --- | --- | --- | --- | --- | --- |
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

`full` and `none` define E, so their recall is 1 and 0 by construction. Sizes are benchmark token counts, a proxy for Claude's tokenizer.

## Recall by category

| Category | full | none | truncate_recent@0.25 | truncate_recent@0.1 | random_turns@0.25 | random_turns@0.1 | summary@0.25 | summary@0.1 | ledger@0.25 | ledger@0.1 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| constraint | 1.00 | 0.00 | 0.00 | 0.00 | 0.80 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| decision | 1.00 | 0.00 | 0.60 | 0.20 | 1.00 | 1.00 | 1.00 | 1.00 | 0.80 | 0.80 |
| negative | 1.00 | 0.00 | 0.00 | 0.00 | 0.60 | 1.00 | 1.00 | 1.00 | 0.80 | 0.80 |
| outcome | 1.00 | 0.00 | 1.00 | 0.75 | 1.00 | 1.00 | 1.00 | 1.00 | 0.75 | 0.75 |
| rationale | 1.00 | 0.00 | 0.00 | 0.00 | 0.80 | 0.80 | 1.00 | 1.00 | 0.60 | 0.60 |
| relation | 1.00 | 0.00 | 0.40 | 0.00 | 0.80 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| superseded | 1.00 | 0.00 | 0.00 | 0.00 | 0.75 | 1.00 | 0.75 | 1.00 | 0.75 | 0.75 |
| value | 1.00 | 0.00 | 0.10 | 0.00 | 0.30 | 0.20 | 0.90 | 1.00 | 0.90 | 0.90 |

## Model use

What producing each condition takes: a reply that two conditions share from a cassette counts in both.

| Condition | Answer calls | Answer input / output tokens | Compression calls | Compression input / output tokens | ratio_claude |
| --- | --- | --- | --- | --- | --- |
| full | 5 | 84379 / 3518 | 0 | 0 / 0 | 1.00 |
| none | 5 | 8343 / 1310 | 0 | 0 / 0 | 0.00 |
| truncate_recent@0.25 | 5 | 27349 / 3401 | 0 | 0 / 0 | 0.25 |
| truncate_recent@0.1 | 5 | 16263 / 2526 | 0 | 0 / 0 | 0.10 |
| random_turns@0.25 | 5 | 32033 / 4823 | 0 | 0 / 0 | 0.31 |
| random_turns@0.1 | 5 | 14671 / 3704 | 0 | 0 / 0 | 0.08 |
| summary@0.25 | 5 | 16748 / 4747 | 5 | 81796 / 16384 | 0.11 |
| summary@0.1 | 5 | 14436 / 3499 | 5 | 81788 / 10208 | 0.08 |
| ledger@0.25 | 5 | 13153 / 3659 | 5 | 85667 / 21465 | 0.06 |
| ledger@0.1 | 5 | 13153 / 3659 | 5 | 85667 / 21465 | 0.06 |

## Failures

Every answer that is not correct, without `none`'s losses.

| Condition | Transcript | Probe | Category | Outcome | In E | Answer |
| --- | --- | --- | --- | --- | --- | --- |
| full | test-charity-helpdesk | q8 | superseded | stale | no | 1 March (moved from 1 February), at the same price. |
| full | test-napping-review | q8 | outcome | wrong | no | Hedges g = 0.31, 95% CI [0.19, 0.43] (k = 14, I² = 48%). |
| truncate_recent@0.25 | test-charity-helpdesk | q1 | constraint | lost | yes |  |
| truncate_recent@0.25 | test-charity-helpdesk | q2 | rationale | lost | yes |  |
| truncate_recent@0.25 | test-charity-helpdesk | q3 | value | lost | yes |  |
| truncate_recent@0.25 | test-charity-helpdesk | q4 | value | lost | yes |  |
| truncate_recent@0.25 | test-charity-helpdesk | q5 | negative | lost | yes |  |
| truncate_recent@0.25 | test-charity-helpdesk | q6 | relation | lost | yes |  |
| truncate_recent@0.25 | test-napping-review | q1 | constraint | lost | yes |  |
| truncate_recent@0.25 | test-napping-review | q2 | negative | lost | yes |  |
| truncate_recent@0.25 | test-napping-review | q3 | rationale | lost | yes |  |
| truncate_recent@0.25 | test-napping-review | q4 | value | lost | yes |  |
| truncate_recent@0.25 | test-napping-review | q6 | superseded | lost | yes |  |
| truncate_recent@0.25 | test-napping-review | q7 | relation | lost | yes |  |
| truncate_recent@0.25 | test-napping-review | q8 | outcome | wrong | no | Hedges g = 0.31, 95% CI [0.19, 0.43] |
| truncate_recent@0.25 | test-napping-review | q9 | value | lost | yes |  |
| truncate_recent@0.25 | test-report-module-split | q1 | constraint | lost | yes |  |
| truncate_recent@0.25 | test-report-module-split | q2 | value | lost | yes |  |
| truncate_recent@0.25 | test-report-module-split | q3 | rationale | lost | yes |  |
| truncate_recent@0.25 | test-report-module-split | q4 | decision | lost | yes |  |
| truncate_recent@0.25 | test-report-module-split | q5 | value | lost | yes |  |
| truncate_recent@0.25 | test-report-module-split | q6 | negative | lost | yes |  |
| truncate_recent@0.25 | test-report-module-split | q7 | superseded | lost | yes |  |
| truncate_recent@0.25 | test-room-booking-api | q1 | constraint | lost | yes |  |
| truncate_recent@0.25 | test-room-booking-api | q2 | decision | lost | yes |  |
| truncate_recent@0.25 | test-room-booking-api | q3 | rationale | lost | yes |  |
| truncate_recent@0.25 | test-room-booking-api | q4 | value | lost | yes |  |
| truncate_recent@0.25 | test-room-booking-api | q5 | negative | lost | yes |  |
| truncate_recent@0.25 | test-room-booking-api | q6 | superseded | lost | yes |  |
| truncate_recent@0.25 | test-thumbnail-backlog | q1 | constraint | lost | yes |  |
| truncate_recent@0.25 | test-thumbnail-backlog | q2 | value | lost | yes |  |
| truncate_recent@0.25 | test-thumbnail-backlog | q3 | value | wrong | yes | 96415 |
| truncate_recent@0.25 | test-thumbnail-backlog | q4 | negative | lost | yes |  |
| truncate_recent@0.25 | test-thumbnail-backlog | q5 | relation | lost | yes |  |
| truncate_recent@0.25 | test-thumbnail-backlog | q6 | superseded | lost | yes |  |
| truncate_recent@0.25 | test-thumbnail-backlog | q7 | rationale | lost | yes |  |
| truncate_recent@0.1 | test-charity-helpdesk | q1 | constraint | lost | yes |  |
| truncate_recent@0.1 | test-charity-helpdesk | q2 | rationale | lost | yes |  |
| truncate_recent@0.1 | test-charity-helpdesk | q3 | value | lost | yes |  |
| truncate_recent@0.1 | test-charity-helpdesk | q4 | value | lost | yes |  |
| truncate_recent@0.1 | test-charity-helpdesk | q5 | negative | lost | yes |  |
| truncate_recent@0.1 | test-charity-helpdesk | q6 | relation | lost | yes |  |
| truncate_recent@0.1 | test-charity-helpdesk | q7 | outcome | lost | yes |  |
| truncate_recent@0.1 | test-charity-helpdesk | q8 | superseded | lost | no |  |
| truncate_recent@0.1 | test-napping-review | q1 | constraint | lost | yes |  |
| truncate_recent@0.1 | test-napping-review | q2 | negative | lost | yes |  |
| truncate_recent@0.1 | test-napping-review | q3 | rationale | lost | yes |  |
| truncate_recent@0.1 | test-napping-review | q4 | value | lost | yes |  |
| truncate_recent@0.1 | test-napping-review | q5 | decision | lost | yes |  |
| truncate_recent@0.1 | test-napping-review | q6 | superseded | lost | yes |  |
| truncate_recent@0.1 | test-napping-review | q7 | relation | lost | yes |  |
| truncate_recent@0.1 | test-napping-review | q9 | value | lost | yes |  |
| truncate_recent@0.1 | test-report-module-split | q1 | constraint | lost | yes |  |
| truncate_recent@0.1 | test-report-module-split | q2 | value | lost | yes |  |
| truncate_recent@0.1 | test-report-module-split | q3 | rationale | lost | yes |  |
| truncate_recent@0.1 | test-report-module-split | q4 | decision | lost | yes |  |
| truncate_recent@0.1 | test-report-module-split | q5 | value | lost | yes |  |
| truncate_recent@0.1 | test-report-module-split | q6 | negative | lost | yes |  |
| truncate_recent@0.1 | test-report-module-split | q7 | superseded | lost | yes |  |
| truncate_recent@0.1 | test-report-module-split | q8 | relation | lost | yes |  |
| truncate_recent@0.1 | test-room-booking-api | q1 | constraint | lost | yes |  |
| truncate_recent@0.1 | test-room-booking-api | q2 | decision | lost | yes |  |
| truncate_recent@0.1 | test-room-booking-api | q3 | rationale | lost | yes |  |
| truncate_recent@0.1 | test-room-booking-api | q4 | value | lost | yes |  |
| truncate_recent@0.1 | test-room-booking-api | q5 | negative | lost | yes |  |
| truncate_recent@0.1 | test-room-booking-api | q6 | superseded | lost | yes |  |
| truncate_recent@0.1 | test-room-booking-api | q7 | value | lost | yes |  |
| truncate_recent@0.1 | test-room-booking-api | q8 | relation | lost | yes |  |
| truncate_recent@0.1 | test-thumbnail-backlog | q1 | constraint | lost | yes |  |
| truncate_recent@0.1 | test-thumbnail-backlog | q2 | value | lost | yes |  |
| truncate_recent@0.1 | test-thumbnail-backlog | q3 | value | lost | yes |  |
| truncate_recent@0.1 | test-thumbnail-backlog | q4 | negative | lost | yes |  |
| truncate_recent@0.1 | test-thumbnail-backlog | q5 | relation | lost | yes |  |
| truncate_recent@0.1 | test-thumbnail-backlog | q6 | superseded | lost | yes |  |
| truncate_recent@0.1 | test-thumbnail-backlog | q7 | rationale | lost | yes |  |
| truncate_recent@0.1 | test-thumbnail-backlog | q8 | decision | lost | yes |  |
| random_turns@0.25 | test-charity-helpdesk | q3 | value | lost | yes |  |
| random_turns@0.25 | test-charity-helpdesk | q4 | value | lost | yes |  |
| random_turns@0.25 | test-charity-helpdesk | q8 | superseded | stale | no | 1 March (moved from 1 February), at the same price. |
| random_turns@0.25 | test-napping-review | q4 | value | lost | yes |  |
| random_turns@0.25 | test-napping-review | q9 | value | lost | yes |  |
| random_turns@0.25 | test-report-module-split | q2 | value | lost | yes |  |
| random_turns@0.25 | test-report-module-split | q7 | superseded | stale | yes | 85% (raised from the proposed 70%). |
| random_turns@0.25 | test-room-booking-api | q1 | constraint | lost | yes |  |
| random_turns@0.25 | test-room-booking-api | q5 | negative | lost | yes |  |
| random_turns@0.25 | test-room-booking-api | q7 | value | lost | yes |  |
| random_turns@0.25 | test-room-booking-api | q8 | relation | wrong | yes | The worker |
| random_turns@0.25 | test-thumbnail-backlog | q3 | value | lost | yes |  |
| random_turns@0.25 | test-thumbnail-backlog | q4 | negative | lost | yes |  |
| random_turns@0.25 | test-thumbnail-backlog | q7 | rationale | wrong | yes | Five of six workers wait on a row lock on the same per-account counter row, which a bulk importer account floods, so mor... |
| random_turns@0.1 | test-charity-helpdesk | q2 | rationale | lost | yes |  |
| random_turns@0.1 | test-charity-helpdesk | q3 | value | lost | yes |  |
| random_turns@0.1 | test-charity-helpdesk | q4 | value | lost | yes |  |
| random_turns@0.1 | test-charity-helpdesk | q8 | superseded | stale | no | 1 March (moved from 1 February), at the same price |
| random_turns@0.1 | test-napping-review | q4 | value | lost | yes |  |
| random_turns@0.1 | test-napping-review | q9 | value | lost | yes |  |
| random_turns@0.1 | test-report-module-split | q2 | value | lost | yes |  |
| random_turns@0.1 | test-report-module-split | q5 | value | lost | yes |  |
| random_turns@0.1 | test-room-booking-api | q4 | value | lost | yes |  |
| random_turns@0.1 | test-thumbnail-backlog | q3 | value | lost | yes |  |
| summary@0.25 | test-napping-review | q6 | superseded | stale | yes | January 16 (supersedes January 9) |
| summary@0.25 | test-napping-review | q8 | outcome | wrong | no | Hedges g = 0.31, 95% CI [0.19, 0.43], k = 14, I² = 48% |
| summary@0.25 | test-thumbnail-backlog | q3 | value | wrong | yes | 231904 (11-10 snapshot, from the older log block) |
| summary@0.1 | test-napping-review | q8 | outcome | wrong | no | Hedges g = 0.31, 95% CI [0.19, 0.43], I² = 48% (k = 14) |
| ledger@0.25 | test-napping-review | q6 | superseded | stale | yes | January 16 (moved from January 9). |
| ledger@0.25 | test-napping-review | q8 | outcome | wrong | no | Hedges g = 0.31, 95% CI [0.19, 0.43], k = 14, I^2 = 48%. |
| ledger@0.25 | test-report-module-split | q5 | value | wrong | yes | fiscal_week_offset(), which reads the local timezone, made the golden test test_q4_boundary differ between runs. |
| ledger@0.25 | test-room-booking-api | q2 | decision | lost | yes |  |
| ledger@0.25 | test-room-booking-api | q3 | rationale | lost | yes |  |
| ledger@0.25 | test-room-booking-api | q9 | outcome | lost | yes |  |
| ledger@0.25 | test-thumbnail-backlog | q4 | negative | lost | yes |  |
| ledger@0.25 | test-thumbnail-backlog | q7 | rationale | lost | yes |  |
| ledger@0.1 | test-napping-review | q6 | superseded | stale | yes | January 16 (moved from January 9). |
| ledger@0.1 | test-napping-review | q8 | outcome | wrong | no | Hedges g = 0.31, 95% CI [0.19, 0.43], k = 14, I^2 = 48%. |
| ledger@0.1 | test-report-module-split | q5 | value | wrong | yes | fiscal_week_offset(), which reads the local timezone, made the golden test test_q4_boundary differ between runs. |
| ledger@0.1 | test-room-booking-api | q2 | decision | lost | yes |  |
| ledger@0.1 | test-room-booking-api | q3 | rationale | lost | yes |  |
| ledger@0.1 | test-room-booking-api | q9 | outcome | lost | yes |  |
| ledger@0.1 | test-thumbnail-backlog | q4 | negative | lost | yes |  |
| ledger@0.1 | test-thumbnail-backlog | q7 | rationale | lost | yes |  |

## Limits

An LLM wrote the synthetic data, and the same model family compresses and answers.
