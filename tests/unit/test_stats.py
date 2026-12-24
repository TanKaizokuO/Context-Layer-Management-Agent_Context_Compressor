import itertools
import statistics

import pytest

from ctxlayer.errors import CtxError
from ctxlayer.eval import stats
from ctxlayer.eval.score import Outcome
from ctxlayer.eval.stats import Difference, Key, Scored

CORRECT, LOST, STALE, WRONG = Outcome.CORRECT, Outcome.LOST, Outcome.STALE, Outcome.WRONG

# Hand-computed example: two transcripts, five probes each.
#          probe          category      full     none     summary  truncate
EXAMPLE = [
    (("a", "q1"), "value", CORRECT, LOST, CORRECT, CORRECT),  # in E
    (("a", "q2"), "value", CORRECT, CORRECT, CORRECT, LOST),  # guessed without context
    (("a", "q3"), "decision", WRONG, LOST, CORRECT, LOST),  # not answerable even with full
    (("a", "q4"), "outcome", CORRECT, WRONG, STALE, LOST),  # in E
    (("a", "q5"), "abstain", CORRECT, LOST, WRONG, CORRECT),  # abstain probes never enter E
    (("b", "q1"), "value", CORRECT, STALE, LOST, LOST),  # in E
    (("b", "q2"), "constraint", CORRECT, LOST, CORRECT, LOST),  # in E
    (("b", "q3"), "decision", LOST, CORRECT, CORRECT, CORRECT),  # full failed
    (("b", "q4"), "outcome", CORRECT, LOST, WRONG, CORRECT),  # in E
    (("b", "q5"), "abstain", CORRECT, CORRECT, CORRECT, CORRECT),
]
E = frozenset({("a", "q1"), ("a", "q4"), ("b", "q1"), ("b", "q2"), ("b", "q4")})


def column(index: int) -> list[Scored]:
    return [Scored(row[0][0], row[0][1], row[1], row[index]) for row in EXAMPLE]


FULL, NONE, SUMMARY, TRUNCATE = column(2), column(3), column(4), column(5)


def rows(transcript: str, outcomes: list[Outcome]) -> list[Scored]:
    return [Scored(transcript, f"q{i}", "value", outcome) for i, outcome in enumerate(outcomes)]


def keys(scored: list[Scored]) -> set[Key]:
    return {row.key for row in scored}


def test_eligibility_by_hand() -> None:
    assert stats.eligibility(FULL, NONE) == E
    assert stats.eligible_share(E, len(FULL)) == 0.5


def test_eligibility_needs_both_controls_to_score_the_same_probes() -> None:
    with pytest.raises(CtxError, match="same probes"):
        stats.eligibility(FULL, NONE[:-1])


def test_rates_by_hand() -> None:
    # Of the 5 eligible: 2 correct (a/q1, b/q2), 1 stale, 1 lost, 1 wrong.
    assert stats.recall(SUMMARY, E) == 2 / 5
    assert stats.corruption_rate(SUMMARY, E) == 2 / 5
    assert stats.recall(TRUNCATE, E) == 2 / 5
    assert stats.corruption_rate(TRUNCATE, E) == 0.0
    assert stats.recall(FULL, E) == 1.0
    assert stats.recall(NONE, E) == 0.0


def test_recall_by_category() -> None:
    assert stats.recall_by_category(SUMMARY, E) == {
        "constraint": 1.0,
        "decision": None,  # no decision probe is eligible
        "outcome": 0.0,
        "value": 0.5,
    }
    assert stats.recall_by_category(iter(SUMMARY), E)["value"] == 0.5


def test_false_memory_rate_counts_found_answers_to_abstain_probes() -> None:
    assert stats.false_memory_rate(SUMMARY) == 0.5
    assert stats.false_memory_rate(FULL) == 0.0
    # An abstain probe the reply left out is `lost`: not a false memory.
    assert stats.false_memory_rate([Scored("a", "q", "abstain", LOST)]) == 0.0


def test_raw_accuracy_is_over_all_probes() -> None:
    assert stats.raw_accuracy(FULL) == 8 / 10
    assert stats.raw_accuracy(SUMMARY) == 6 / 10


def test_empty_denominators_give_none() -> None:
    no_abstain = [row for row in FULL if row.category != "abstain"]
    assert stats.recall(SUMMARY, frozenset()) is None
    assert stats.corruption_rate(SUMMARY, frozenset()) is None
    assert stats.recall_by_category(SUMMARY, frozenset()) == dict.fromkeys(
        ("constraint", "decision", "outcome", "value")
    )
    assert stats.false_memory_rate(no_abstain) is None
    assert stats.raw_accuracy([]) is None
    assert stats.eligible_share(frozenset(), 0) is None
    assert stats.eligible_share(frozenset(), 10) == 0.0
    assert stats.paired_bootstrap(SUMMARY, TRUNCATE, frozenset()) is None


def test_an_eligible_probe_without_an_answer_is_an_error() -> None:
    partial = [row for row in SUMMARY if row.key != ("b", "q2")]
    for call in (stats.recall, stats.corruption_rate, stats.recall_by_category):
        with pytest.raises(CtxError, match="no scored answer"):
            call(partial, E)
    with pytest.raises(CtxError, match="no scored answer"):
        stats.paired_bootstrap(SUMMARY, partial, E)


def test_duplicate_answers_are_an_error() -> None:
    with pytest.raises(CtxError, match="two scored answers"):
        stats.recall(SUMMARY + SUMMARY[:1], E)


def test_weak_benchmark_threshold() -> None:
    assert stats.WEAK_BENCHMARK_BELOW == 0.8


# Wilson score interval, 95%, no continuity correction ("method 3"): the four examples of Table I
# in R. G. Newcombe, "Two-sided confidence intervals for the single proportion: comparison of seven
# methods", Statistics in Medicine 17 (1998), 857-872.
@pytest.mark.parametrize(
    "successes,trials,low,high",
    [
        (81, 263, 0.2553, 0.3662),
        (15, 148, 0.0624, 0.1605),
        (0, 20, 0.0000, 0.1611),
        (1, 29, 0.0061, 0.1718),
    ],
)
def test_wilson_against_newcombe(successes: int, trials: int, low: float, high: float) -> None:
    interval = stats.wilson_interval(successes, trials)
    assert interval is not None
    assert interval == pytest.approx((low, high), abs=5e-5)


def test_wilson_ends_are_exact_and_empty_is_none() -> None:
    assert stats.wilson_interval(0, 0) is None
    for trials in range(1, 60):
        none_right, all_right = (stats.wilson_interval(k, trials) for k in (0, trials))
        assert none_right is not None and none_right[0] == 0.0
        assert all_right is not None and all_right[1] == 1.0
        assert all_right[0] == pytest.approx(1 - none_right[1])


@pytest.mark.parametrize("successes,trials", [(-1, 5), (6, 5), (0, -1)])
def test_wilson_rejects_impossible_counts(successes: int, trials: int) -> None:
    with pytest.raises(CtxError):
        stats.wilson_interval(successes, trials)


# Five transcripts of different sizes, so that pooling and clustering both matter.
SIZES_AND_HITS = [(3, 3, 1), (4, 2, 2), (2, 2, 0), (5, 1, 3), (6, 5, 2)]  # size, new, baseline


def five_transcripts() -> tuple[list[Scored], list[Scored]]:
    new: list[Scored] = []
    base: list[Scored] = []
    for name, (size, hits, base_hits) in zip("abcde", SIZES_AND_HITS, strict=True):
        new += rows(name, [CORRECT] * hits + [LOST] * (size - hits))
        base += rows(name, [CORRECT] * base_hits + [LOST] * (size - base_hits))
    return new, base


def test_bootstrap_is_reproducible_by_seed() -> None:
    new, base = five_transcripts()
    first = stats.paired_bootstrap(new, base, keys(new))
    assert first == stats.paired_bootstrap(new, base, keys(new))
    assert first == stats.paired_bootstrap(new, base, keys(new), seed=7, resamples=10_000)
    # Row order does not matter.
    assert first == stats.paired_bootstrap(new[::-1], base[::-1], keys(new))
    few = [stats.paired_bootstrap(new, base, keys(new), resamples=50, seed=s) for s in (7, 8)]
    assert few[0] != few[1]


def test_bootstrap_matches_the_exact_cluster_distribution() -> None:
    new, base = five_transcripts()
    result = stats.paired_bootstrap(new, base, keys(new))
    assert result is not None
    assert result.estimate == pytest.approx((13 - 8) / 20)
    # All 5^5 equally likely draws of whole transcripts, pooled over their probes.
    exact = [
        sum(new_hits - base_hits for _, new_hits, base_hits in draw) / sum(d[0] for d in draw)
        for draw in itertools.product(SIZES_AND_HITS, repeat=5)
    ]
    # The distribution has steps, so bracket each end between the exact percentiles half a
    # point either side of 2.5% and 97.5%.
    cuts = statistics.quantiles(exact, n=200, method="inclusive")  # cuts[i] is (i + 1) / 2 %
    assert cuts[3] <= result.low <= cuts[5]
    assert cuts[193] <= result.high <= cuts[195]


def test_bootstrap_interval_that_includes_zero_is_not_measurable() -> None:
    new = rows("a", [CORRECT]) + rows("b", [LOST])
    base = rows("a", [LOST]) + rows("b", [LOST])
    result = stats.paired_bootstrap(new, base, keys(new))
    assert result == Difference(0.5, 0.0, 1.0)
    assert result is not None and not result.measurable


def test_bootstrap_interval_away_from_zero_is_measurable_in_both_directions() -> None:
    good = rows("a", [CORRECT, CORRECT]) + rows("b", [CORRECT])
    bad = rows("a", [LOST, WRONG]) + rows("b", [STALE])
    better = stats.paired_bootstrap(good, bad, keys(good))
    worse = stats.paired_bootstrap(bad, good, keys(good))
    assert better == Difference(1.0, 1.0, 1.0) and better.measurable
    assert worse == Difference(-1.0, -1.0, -1.0) and worse.measurable


def test_bootstrap_is_paired() -> None:
    # Recall differs a lot between transcripts, but never between the two conditions.
    same = rows("a", [CORRECT] * 4) + rows("b", [LOST] * 4)
    assert stats.paired_bootstrap(same, same, keys(same)) == Difference(0.0, 0.0, 0.0)


def test_bootstrap_uses_only_eligible_probes() -> None:
    result = stats.paired_bootstrap(SUMMARY, TRUNCATE, E)
    assert result is not None
    assert result.estimate == 0.0  # 2 of 5 each
    assert not result.measurable


def test_bootstrap_needs_two_transcripts() -> None:
    new = rows("a", [CORRECT, CORRECT])
    base = rows("a", [LOST, LOST])
    assert stats.paired_bootstrap(new, base, keys(new)) is None


def test_bootstrap_rejects_too_few_resamples() -> None:
    with pytest.raises(CtxError, match="resamples"):
        stats.paired_bootstrap(SUMMARY, TRUNCATE, E, resamples=1)
