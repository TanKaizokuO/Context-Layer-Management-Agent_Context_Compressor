# Benchmark report

- Split: longmemeval (12 transcripts, 12 probes)
- Answerer model: claude-haiku-5-5
- Eligible set E: 10 of 12 probes (|E|/N = 0.83)
- Live longmemeval-split runs: 2 (started 2 times)

## Results

| Condition | Fact recall (95% Wilson) | Minus truncate_recent (95% bootstrap) | Corruption | False memory | Raw accuracy | Size / source | Over budget |
| --- | --- | --- | --- | --- | --- | --- | --- |
| full | 1.00 [0.72, 1.00] | - | 0.00 | n/a | 0.83 | 1.00 | 0 |
| none | 0.00 [0.00, 0.28] | - | 0.00 | n/a | 0.00 | 0.00 | 0 |
| lingua@0.25 | 0.60 [0.31, 0.83] | - | 0.00 | n/a | 0.50 | 0.24 | 0 |
| extractive@0.25 | 0.40 [0.17, 0.69] | - | 0.00 | n/a | 0.33 | 0.25 | 0 |

`full` and `none` define E, so their recall is 1 and 0 by construction. Sizes are benchmark token counts, a proxy for Claude's tokenizer.

## Recall by category

| Category | full | none | lingua@0.25 | extractive@0.25 |
| --- | --- | --- | --- | --- |
| knowledge-update | 1.00 | 0.00 | 0.50 | 0.00 |
| multi-session | 1.00 | 0.00 | 0.50 | 0.50 |
| single-session-user | 1.00 | 0.00 | 0.67 | 0.33 |
| temporal-reasoning | 1.00 | 0.00 | 0.67 | 0.67 |

## Judge

claude-sonnet-5-6 labelled every answer without seeing its condition. It agreed with 40 of 40 calibration pairs. `stale_or_wrong` counts as corruption and `declined` as lost. An answer given as not found is always lost.

| Condition | correct | stale_or_wrong | declined |
| --- | --- | --- | --- |
| full | 10 | 1 | 1 |
| none | 0 | 0 | 12 |
| lingua@0.25 | 6 | 1 | 5 |
| extractive@0.25 | 4 | 1 | 7 |

## Model use

What producing each condition takes: a reply that two conditions share from a cassette counts in both.

| Condition | Answer calls | Answer input / output tokens | Compression calls | Compression input / output tokens | ratio_claude |
| --- | --- | --- | --- | --- | --- |
| full | 12 | 121516 / 4698 | 0 | 0 / 0 | 1.00 |
| none | 12 | 16936 / 1062 | 0 | 0 / 0 | 0.00 |
| lingua@0.25 | 12 | 43456 / 4369 | 0 | 0 / 0 | 0.25 |
| extractive@0.25 | 12 | 43239 / 3210 | 0 | 0 / 0 | 0.25 |

## Failures

Every answer that is not correct, without `none`'s losses.

| Condition | Transcript | Probe | Category | Outcome | In E | Answer |
| --- | --- | --- | --- | --- | --- | --- |
| full | 07741c45 | q1 | knowledge-update | wrong | no | Under the bed; they plan to move them to a shoe rack in the closet. |
| full | 09ba9854 | q1 | multi-session | lost | no |  |
| lingua@0.25 | 58bf7951 | q1 | single-session-user | lost | yes |  |
| lingua@0.25 | 07741c45 | q1 | knowledge-update | lost | no |  |
| lingua@0.25 | b6019101 | q1 | knowledge-update | lost | yes |  |
| lingua@0.25 | bcbe585f | q1 | temporal-reasoning | lost | yes |  |
| lingua@0.25 | gpt4_7fce9456 | q1 | multi-session | lost | yes |  |
| lingua@0.25 | 09ba9854 | q1 | multi-session | wrong | no | About $30-40 (taxi ~$60 vs. train ~$20-30) |
| extractive@0.25 | 58bf7951 | q1 | single-session-user | lost | yes |  |
| extractive@0.25 | c8c3f81d | q1 | single-session-user | lost | yes |  |
| extractive@0.25 | 07741c45 | q1 | knowledge-update | lost | no |  |
| extractive@0.25 | b6019101 | q1 | knowledge-update | lost | yes |  |
| extractive@0.25 | 6071bd76 | q1 | knowledge-update | lost | yes |  |
| extractive@0.25 | gpt4_d31cdae3 | q1 | temporal-reasoning | lost | yes |  |
| extractive@0.25 | gpt4_7fce9456 | q1 | multi-session | lost | yes |  |
| extractive@0.25 | 09ba9854 | q1 | multi-session | wrong | no | About ¥12,000-17,000 (~$110-160) saved: a taxi is ¥15,000-20,000 daytime vs. ¥3,020 for the N'EX train (estimate; the ho... |

## Limits

The questions come from LongMemEval's oracle file, which has fewer distractors than its other files. The same model family compresses, answers and judges.
