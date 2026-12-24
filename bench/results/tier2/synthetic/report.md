# Benchmark report

- Split: test (5 transcripts, 50 probes)
- Answerer model: claude-haiku-5-5
- Eligible set E: 43 of 50 probes (|E|/N = 0.86)
- Live test-split runs: 2 (started 3 times)

## Results

| Condition | Fact recall (95% Wilson) | Minus truncate_recent (95% bootstrap) | Corruption | False memory | Raw accuracy | Size / source | Over budget |
| --- | --- | --- | --- | --- | --- | --- | --- |
| full | 1.00 [0.92, 1.00] | - | 0.00 | 0.00 | 0.96 | 1.00 | 0 |
| none | 0.00 [0.00, 0.08] | - | 0.00 | 0.00 | 0.10 | 0.00 | 0 |
| lingua@0.25 | 0.12 [0.05, 0.24] | - | 0.09 | 0.00 | 0.20 | 0.25 | 1 |
| lingua@0.1 | 0.00 [0.00, 0.08] | - | 0.00 | 0.00 | 0.10 | 0.10 | 5 |
| extractive@0.25 | 0.77 [0.62, 0.87] | - | 0.02 | 0.00 | 0.76 | 0.25 | 0 |
| extractive@0.1 | 0.72 [0.57, 0.83] | - | 0.07 | 0.00 | 0.74 | 0.10 | 0 |

`full` and `none` define E, so their recall is 1 and 0 by construction. Sizes are benchmark token counts, a proxy for Claude's tokenizer.

## Recall by category

| Category | full | none | lingua@0.25 | lingua@0.1 | extractive@0.25 | extractive@0.1 |
| --- | --- | --- | --- | --- | --- | --- |
| constraint | 1.00 | 0.00 | 0.20 | 0.00 | 0.80 | 0.80 |
| decision | 1.00 | 0.00 | 0.00 | 0.00 | 0.60 | 0.60 |
| negative | 1.00 | 0.00 | 0.20 | 0.00 | 0.80 | 0.60 |
| outcome | 1.00 | 0.00 | 0.00 | 0.00 | 0.50 | 0.50 |
| rationale | 1.00 | 0.00 | 0.20 | 0.00 | 0.60 | 0.60 |
| relation | 1.00 | 0.00 | 0.20 | 0.00 | 0.80 | 0.80 |
| superseded | 1.00 | 0.00 | 0.25 | 0.00 | 1.00 | 0.75 |
| value | 1.00 | 0.00 | 0.00 | 0.00 | 0.90 | 0.90 |

## Model use

What producing each condition takes: a reply that two conditions share from a cassette counts in both.

| Condition | Answer calls | Answer input / output tokens | Compression calls | Compression input / output tokens | ratio_claude |
| --- | --- | --- | --- | --- | --- |
| full | 5 | 84379 / 3518 | 0 | 0 / 0 | 1.00 |
| none | 5 | 8343 / 1310 | 0 | 0 / 0 | 0.00 |
| lingua@0.25 | 5 | 24943 / 5757 | 0 | 0 / 0 | 0.22 |
| lingua@0.1 | 5 | 14745 / 1890 | 0 | 0 / 0 | 0.08 |
| extractive@0.25 | 5 | 27434 / 4562 | 0 | 0 / 0 | 0.25 |
| extractive@0.1 | 5 | 16385 / 4194 | 0 | 0 / 0 | 0.11 |

## Failures

Every answer that is not correct, without `none`'s losses.

| Condition | Transcript | Probe | Category | Outcome | In E | Answer |
| --- | --- | --- | --- | --- | --- | --- |
| full | test-charity-helpdesk | q8 | superseded | stale | no | 1 March (moved from 1 February), at the same price. |
| full | test-napping-review | q8 | outcome | wrong | no | Hedges g = 0.31, 95% CI [0.19, 0.43] (k = 14, I² = 48%). |
| lingua@0.25 | test-charity-helpdesk | q1 | constraint | lost | yes |  |
| lingua@0.25 | test-charity-helpdesk | q2 | rationale | lost | yes |  |
| lingua@0.25 | test-charity-helpdesk | q3 | value | lost | yes |  |
| lingua@0.25 | test-charity-helpdesk | q4 | value | lost | yes |  |
| lingua@0.25 | test-charity-helpdesk | q5 | negative | lost | yes |  |
| lingua@0.25 | test-charity-helpdesk | q6 | relation | lost | yes |  |
| lingua@0.25 | test-charity-helpdesk | q7 | outcome | lost | yes |  |
| lingua@0.25 | test-charity-helpdesk | q8 | superseded | lost | no |  |
| lingua@0.25 | test-charity-helpdesk | q9 | decision | lost | yes |  |
| lingua@0.25 | test-napping-review | q1 | constraint | lost | yes |  |
| lingua@0.25 | test-napping-review | q2 | negative | wrong | yes | It failed (the tool returned a failure). |
| lingua@0.25 | test-napping-review | q3 | rationale | lost | yes |  |
| lingua@0.25 | test-napping-review | q4 | value | lost | yes |  |
| lingua@0.25 | test-napping-review | q5 | decision | lost | yes |  |
| lingua@0.25 | test-napping-review | q6 | superseded | lost | yes |  |
| lingua@0.25 | test-napping-review | q8 | outcome | lost | no |  |
| lingua@0.25 | test-napping-review | q9 | value | lost | yes |  |
| lingua@0.25 | test-report-module-split | q1 | constraint | lost | yes |  |
| lingua@0.25 | test-report-module-split | q2 | value | lost | yes |  |
| lingua@0.25 | test-report-module-split | q3 | rationale | lost | yes |  |
| lingua@0.25 | test-report-module-split | q4 | decision | lost | yes |  |
| lingua@0.25 | test-report-module-split | q5 | value | lost | yes |  |
| lingua@0.25 | test-report-module-split | q6 | negative | lost | yes |  |
| lingua@0.25 | test-report-module-split | q7 | superseded | lost | yes |  |
| lingua@0.25 | test-report-module-split | q8 | relation | lost | yes |  |
| lingua@0.25 | test-report-module-split | q9 | outcome | lost | yes |  |
| lingua@0.25 | test-room-booking-api | q2 | decision | lost | yes |  |
| lingua@0.25 | test-room-booking-api | q3 | rationale | lost | yes |  |
| lingua@0.25 | test-room-booking-api | q4 | value | lost | yes |  |
| lingua@0.25 | test-room-booking-api | q7 | value | lost | yes |  |
| lingua@0.25 | test-room-booking-api | q8 | relation | lost | yes |  |
| lingua@0.25 | test-room-booking-api | q9 | outcome | lost | yes |  |
| lingua@0.25 | test-thumbnail-backlog | q1 | constraint | lost | yes |  |
| lingua@0.25 | test-thumbnail-backlog | q2 | value | lost | yes |  |
| lingua@0.25 | test-thumbnail-backlog | q3 | value | wrong | yes | 5531 |
| lingua@0.25 | test-thumbnail-backlog | q4 | negative | lost | yes |  |
| lingua@0.25 | test-thumbnail-backlog | q5 | relation | wrong | yes | Photos |
| lingua@0.25 | test-thumbnail-backlog | q6 | superseded | lost | yes |  |
| lingua@0.25 | test-thumbnail-backlog | q8 | decision | wrong | yes | Rate limiting (limit) the imports |
| lingua@0.25 | test-thumbnail-backlog | q9 | outcome | lost | yes |  |
| lingua@0.1 | test-charity-helpdesk | q1 | constraint | lost | yes |  |
| lingua@0.1 | test-charity-helpdesk | q2 | rationale | lost | yes |  |
| lingua@0.1 | test-charity-helpdesk | q3 | value | lost | yes |  |
| lingua@0.1 | test-charity-helpdesk | q4 | value | lost | yes |  |
| lingua@0.1 | test-charity-helpdesk | q5 | negative | lost | yes |  |
| lingua@0.1 | test-charity-helpdesk | q6 | relation | lost | yes |  |
| lingua@0.1 | test-charity-helpdesk | q7 | outcome | lost | yes |  |
| lingua@0.1 | test-charity-helpdesk | q8 | superseded | lost | no |  |
| lingua@0.1 | test-charity-helpdesk | q9 | decision | lost | yes |  |
| lingua@0.1 | test-napping-review | q1 | constraint | lost | yes |  |
| lingua@0.1 | test-napping-review | q2 | negative | lost | yes |  |
| lingua@0.1 | test-napping-review | q3 | rationale | lost | yes |  |
| lingua@0.1 | test-napping-review | q4 | value | lost | yes |  |
| lingua@0.1 | test-napping-review | q5 | decision | lost | yes |  |
| lingua@0.1 | test-napping-review | q6 | superseded | lost | yes |  |
| lingua@0.1 | test-napping-review | q7 | relation | lost | yes |  |
| lingua@0.1 | test-napping-review | q8 | outcome | lost | no |  |
| lingua@0.1 | test-napping-review | q9 | value | lost | yes |  |
| lingua@0.1 | test-report-module-split | q1 | constraint | lost | yes |  |
| lingua@0.1 | test-report-module-split | q2 | value | lost | yes |  |
| lingua@0.1 | test-report-module-split | q3 | rationale | lost | yes |  |
| lingua@0.1 | test-report-module-split | q4 | decision | lost | yes |  |
| lingua@0.1 | test-report-module-split | q5 | value | lost | yes |  |
| lingua@0.1 | test-report-module-split | q6 | negative | lost | yes |  |
| lingua@0.1 | test-report-module-split | q7 | superseded | lost | yes |  |
| lingua@0.1 | test-report-module-split | q8 | relation | lost | yes |  |
| lingua@0.1 | test-report-module-split | q9 | outcome | lost | yes |  |
| lingua@0.1 | test-room-booking-api | q1 | constraint | lost | yes |  |
| lingua@0.1 | test-room-booking-api | q2 | decision | lost | yes |  |
| lingua@0.1 | test-room-booking-api | q3 | rationale | lost | yes |  |
| lingua@0.1 | test-room-booking-api | q4 | value | lost | yes |  |
| lingua@0.1 | test-room-booking-api | q5 | negative | lost | yes |  |
| lingua@0.1 | test-room-booking-api | q6 | superseded | lost | yes |  |
| lingua@0.1 | test-room-booking-api | q7 | value | lost | yes |  |
| lingua@0.1 | test-room-booking-api | q8 | relation | lost | yes |  |
| lingua@0.1 | test-room-booking-api | q9 | outcome | lost | yes |  |
| lingua@0.1 | test-thumbnail-backlog | q1 | constraint | lost | yes |  |
| lingua@0.1 | test-thumbnail-backlog | q2 | value | lost | yes |  |
| lingua@0.1 | test-thumbnail-backlog | q3 | value | lost | yes |  |
| lingua@0.1 | test-thumbnail-backlog | q4 | negative | lost | yes |  |
| lingua@0.1 | test-thumbnail-backlog | q5 | relation | lost | yes |  |
| lingua@0.1 | test-thumbnail-backlog | q6 | superseded | lost | yes |  |
| lingua@0.1 | test-thumbnail-backlog | q7 | rationale | lost | yes |  |
| lingua@0.1 | test-thumbnail-backlog | q8 | decision | lost | yes |  |
| lingua@0.1 | test-thumbnail-backlog | q9 | outcome | lost | yes |  |
| extractive@0.25 | test-charity-helpdesk | q8 | superseded | stale | no | 1 March (changed from 1 February, same price). |
| extractive@0.25 | test-napping-review | q8 | outcome | wrong | no | Hedges g = 0.31, 95% CI [0.19, 0.43], k = 14, I^2 = 48% |
| extractive@0.25 | test-report-module-split | q1 | constraint | wrong | yes | The re-exported names, such as render_summary, must stay available because outside callers use them. |
| extractive@0.25 | test-report-module-split | q2 | value | lost | yes |  |
| extractive@0.25 | test-report-module-split | q3 | rationale | lost | yes |  |
| extractive@0.25 | test-report-module-split | q4 | decision | lost | yes |  |
| extractive@0.25 | test-report-module-split | q9 | outcome | lost | yes |  |
| extractive@0.25 | test-room-booking-api | q2 | decision | lost | yes |  |
| extractive@0.25 | test-room-booking-api | q3 | rationale | lost | yes |  |
| extractive@0.25 | test-room-booking-api | q5 | negative | lost | yes |  |
| extractive@0.25 | test-room-booking-api | q8 | relation | lost | yes |  |
| extractive@0.25 | test-room-booking-api | q9 | outcome | lost | yes |  |
| extractive@0.1 | test-napping-review | q8 | outcome | wrong | no | Hedges g = 0.31, 95% CI [0.19, 0.43] |
| extractive@0.1 | test-report-module-split | q1 | constraint | wrong | yes | The re-exported names, such as render_summary |
| extractive@0.1 | test-report-module-split | q2 | value | lost | yes |  |
| extractive@0.1 | test-report-module-split | q3 | rationale | lost | yes |  |
| extractive@0.1 | test-report-module-split | q4 | decision | lost | yes |  |
| extractive@0.1 | test-report-module-split | q6 | negative | lost | yes |  |
| extractive@0.1 | test-report-module-split | q7 | superseded | lost | yes |  |
| extractive@0.1 | test-report-module-split | q9 | outcome | lost | yes |  |
| extractive@0.1 | test-room-booking-api | q2 | decision | wrong | yes | Page-based: page and per_page query parameters (e.g. page=2&per_page=50) |
| extractive@0.1 | test-room-booking-api | q3 | rationale | lost | yes |  |
| extractive@0.1 | test-room-booking-api | q5 | negative | lost | yes |  |
| extractive@0.1 | test-room-booking-api | q8 | relation | wrong | yes | The worker |
| extractive@0.1 | test-room-booking-api | q9 | outcome | lost | yes |  |

## Limits

An LLM wrote the synthetic data, and the same model family compresses and answers.
