# Cross-session evaluation

2 two-session scenarios, 34 probes, answerer `claude-haiku-5-5`, 8 recorded model calls. **Illustrative only:** no interval is given, because two scenarios are too few for one.

`loaded_ledger` answers from the facts saved over both sessions; `session2_only` from the text of session 2. A fact stated only in session 1 is not in session 2, so what `session2_only` scores on those probes follows from the design and is not a finding.

## Correct answers by probe type

| Probe type | loaded_ledger | session2_only |
| --- | --- | --- |
| Stated only in session 1 | 10/10 | 0/10 |
| Changed in session 2 | 7/10 | 10/10 |
| Stated only in session 2 | 10/10 | 10/10 |
| Never stated | 4/4 | 4/4 |
| All stated facts | 27/30 | 20/30 |

For a fact never stated, `correct` means the answerer said it was not there. There are no `full` and `none` runs, so these are plain counts, not the fact recall of `docs/metric.md`.

## Lost, stale and wrong

| Probe type | loaded_ledger (lost / stale / wrong) | session2_only (lost / stale / wrong) |
| --- | --- | --- |
| Stated only in session 1 | 0 / 0 / 0 | 10 / 0 / 0 |
| Changed in session 2 | 0 / 3 / 0 | 0 / 0 / 0 |
| Stated only in session 2 | 0 / 0 / 0 | 0 / 0 / 0 |
| Never stated | 0 / 0 / 0 | 0 / 0 / 0 |

## Contexts

| Scenario | Condition | Context tokens | Budget | Correct |
| --- | --- | --- | --- | --- |
| session-backup-move | loaded_ledger | 877 | 4000 | 15/17 |
| session-backup-move | session2_only | 3019 | 4000 | 12/17 |
| session-choir-tour | loaded_ledger | 909 | 4000 | 16/17 |
| session-choir-tour | session2_only | 2772 | 4000 | 12/17 |

## Ledger updates

| Scenario | Session | Proposed | Saved | Not saved | Stored facts superseded |
| --- | --- | --- | --- | --- | --- |
| session-backup-move | 1 | 13 | 12 | 1 unverified_number | 0 |
| session-backup-move | 2 | 11 | 9 | 2 unverified_number | 3 |
| session-choir-tour | 1 | 17 | 17 | 0 | 0 |
| session-choir-tour | 2 | 14 | 13 | 1 unverified_number | 4 |

## Every answer that was not correct

| Scenario | Probe | Condition | Outcome | Answer |
| --- | --- | --- | --- | --- |
| session-backup-move | c1 | loaded_ledger | stale | 22:30 daily (cron entry '30 22 * * *'); no change to this time is recorded. |
| session-backup-move | c2 | loaded_ledger | stale | 60 days. |
| session-backup-move | a1 | session2_only | lost |  |
| session-backup-move | a2 | session2_only | lost |  |
| session-backup-move | a3 | session2_only | lost |  |
| session-backup-move | a4 | session2_only | lost |  |
| session-backup-move | a5 | session2_only | lost |  |
| session-choir-tour | c5 | loaded_ledger | stale | £9,500 |
| session-choir-tour | a1 | session2_only | lost |  |
| session-choir-tour | a2 | session2_only | lost |  |
| session-choir-tour | a3 | session2_only | lost |  |
| session-choir-tour | a4 | session2_only | lost |  |
| session-choir-tour | a5 | session2_only | lost |  |
