# Benchmark report

- Split: longmemeval (12 transcripts, 12 probes)
- Answerer model: claude-haiku-5-5
- Eligible set E: 10 of 12 probes (|E|/N = 0.83)
- Live longmemeval-split runs: 1 (started 1 times)

## Results

| Condition | Fact recall (95% Wilson) | Minus truncate_recent (95% bootstrap) | Corruption | False memory | Raw accuracy | Size / source | Over budget |
| --- | --- | --- | --- | --- | --- | --- | --- |
| full | 1.00 [0.72, 1.00] | - | 0.00 | n/a | 0.83 | 1.00 | 0 |
| none | 0.00 [0.00, 0.28] | - | 0.00 | n/a | 0.00 | 0.00 | 0 |
| truncate_recent@0.25 | 0.10 [0.02, 0.40] | - | 0.00 | n/a | 0.08 | 0.25 | 0 |
| summary@0.25 | 0.90 [0.60, 0.98] | +0.80 [+0.50, +1.00] | 0.10 | n/a | 0.75 | 0.13 | 0 |
| ledger@0.25 | 0.70 [0.40, 0.89] | +0.60 [+0.30, +0.90] | 0.10 | n/a | 0.58 | 0.10 | 0 |

`full` and `none` define E, so their recall is 1 and 0 by construction. Sizes are benchmark token counts, a proxy for Claude's tokenizer.

## Recall by category

| Category | full | none | truncate_recent@0.25 | summary@0.25 | ledger@0.25 |
| --- | --- | --- | --- | --- | --- |
| knowledge-update | 1.00 | 0.00 | 0.00 | 1.00 | 0.50 |
| multi-session | 1.00 | 0.00 | 0.00 | 0.50 | 0.00 |
| single-session-user | 1.00 | 0.00 | 0.33 | 1.00 | 1.00 |
| temporal-reasoning | 1.00 | 0.00 | 0.00 | 1.00 | 1.00 |

## Judge

claude-sonnet-5-6 labelled every answer without seeing its condition. It agreed with 40 of 40 calibration pairs. `stale_or_wrong` counts as corruption and `declined` as lost. An answer given as not found is always lost.

| Condition | correct | stale_or_wrong | declined |
| --- | --- | --- | --- |
| full | 10 | 1 | 1 |
| none | 0 | 0 | 12 |
| truncate_recent@0.25 | 1 | 1 | 10 |
| summary@0.25 | 9 | 2 | 1 |
| ledger@0.25 | 7 | 2 | 3 |

## Model use

What producing each condition takes: a reply that two conditions share from a cassette counts in both.

| Condition | Answer calls | Answer input / output tokens | Compression calls | Compression input / output tokens | ratio_claude |
| --- | --- | --- | --- | --- | --- |
| full | 12 | 121516 / 4698 | 0 | 0 / 0 | 1.00 |
| none | 12 | 16936 / 1062 | 0 | 0 / 0 | 0.00 |
| truncate_recent@0.25 | 12 | 42612 / 2316 | 0 | 0 / 0 | 0.25 |
| summary@0.25 | 12 | 30208 / 3588 | 12 | 118362 / 18916 | 0.13 |
| ledger@0.25 | 12 | 26241 / 2793 | 12 | 127681 / 44864 | 0.09 |

## Failures

Every answer that is not correct, without `none`'s losses.

| Condition | Transcript | Probe | Category | Outcome | In E | Answer |
| --- | --- | --- | --- | --- | --- | --- |
| full | 07741c45 | q1 | knowledge-update | wrong | no | Under the bed; they plan to move them to a shoe rack in the closet. |
| full | 09ba9854 | q1 | multi-session | lost | no |  |
| truncate_recent@0.25 | 58bf7951 | q1 | single-session-user | lost | yes |  |
| truncate_recent@0.25 | ad7109d1 | q1 | single-session-user | lost | yes |  |
| truncate_recent@0.25 | 07741c45 | q1 | knowledge-update | lost | no |  |
| truncate_recent@0.25 | b6019101 | q1 | knowledge-update | lost | yes |  |
| truncate_recent@0.25 | 6071bd76 | q1 | knowledge-update | lost | yes |  |
| truncate_recent@0.25 | gpt4_d31cdae3 | q1 | temporal-reasoning | lost | yes |  |
| truncate_recent@0.25 | gpt4_4edbafa2 | q1 | temporal-reasoning | lost | yes |  |
| truncate_recent@0.25 | bcbe585f | q1 | temporal-reasoning | lost | yes |  |
| truncate_recent@0.25 | 720133ac | q1 | multi-session | lost | yes |  |
| truncate_recent@0.25 | gpt4_7fce9456 | q1 | multi-session | lost | yes |  |
| truncate_recent@0.25 | 09ba9854 | q1 | multi-session | wrong | no | About $30–$40 (taxi ~$60 minus train ~$20–$30) |
| summary@0.25 | 07741c45 | q1 | knowledge-update | lost | no |  |
| summary@0.25 | gpt4_7fce9456 | q1 | multi-session | wrong | yes | 5, including the townhouse (bungalow Jan 22, Cedar Creek Feb 1, 1-bedroom condo Feb 10, 2-bedroom condo Feb 15, townhous... |
| summary@0.25 | 09ba9854 | q1 | multi-session | wrong | no | About ¥12,000–17,000 (roughly $110–190) less. This uses the N'EX fare to Shinjuku (¥3,020, about $28) against a daytime ... |
| ledger@0.25 | 07741c45 | q1 | knowledge-update | wrong | no | Under your bed |
| ledger@0.25 | 6071bd76 | q1 | knowledge-update | lost | yes |  |
| ledger@0.25 | 720133ac | q1 | multi-session | lost | yes |  |
| ledger@0.25 | gpt4_7fce9456 | q1 | multi-session | wrong | yes | 5 in total, including the Brookside townhouse (viewed Feb 22, offer Feb 25). The other 4 were the Oakwood bungalow (Jan ... |
| ledger@0.25 | 09ba9854 | q1 | multi-session | lost | no |  |

## Limits

The questions come from LongMemEval's oracle file, which has fewer distractors than its other files. The same model family compresses, answers and judges.
