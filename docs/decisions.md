# Decisions

Copied from `BUILD_PLAN.md` section 5.3.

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
