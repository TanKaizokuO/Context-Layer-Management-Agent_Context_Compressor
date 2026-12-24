"""The metric of `docs/metric.md`: eligibility, rates and their uncertainty. Standard library only.

A "condition" is the scored answers of one condition (`full`, `none`, or a compressor at one
budget) over the whole dataset. Every rate is None when its denominator is empty, never 0 or 1.
"""

from __future__ import annotations

import math
import random
import statistics
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass

from ctxlayer.errors import CtxError
from ctxlayer.eval.score import Outcome

ABSTAIN = "abstain"
WEAK_BENCHMARK_BELOW = 0.8  # |E| / N under this opens the report with a warning
RESAMPLES = 10_000
SEED = 7
_Z95 = statistics.NormalDist().inv_cdf(0.975)

Key = tuple[str, str]  # (transcript id, probe id)


@dataclass(frozen=True)
class Scored:
    transcript_id: str
    probe_id: str
    category: str
    outcome: Outcome

    @property
    def key(self) -> Key:
        return (self.transcript_id, self.probe_id)


@dataclass(frozen=True)
class Difference:
    """A recall difference with its 95% bootstrap interval."""

    estimate: float
    low: float
    high: float

    @property
    def measurable(self) -> bool:
        """False when the interval includes 0: say "no measurable difference"."""
        return self.low > 0 or self.high < 0


def _by_key(rows: Iterable[Scored]) -> dict[Key, Scored]:
    found: dict[Key, Scored] = {}
    for row in rows:
        if row.key in found:
            raise CtxError(f"two scored answers for {row.key}")
        found[row.key] = row
    return found


def _eligible_rows(rows: Iterable[Scored], eligible: Collection[Key]) -> list[Scored]:
    """The rows of one condition that are in `E`. All of `E` must be there."""
    by_key = _by_key(rows)
    missing = sorted(set(eligible) - set(by_key))
    if missing:
        raise CtxError(f"{len(missing)} eligible probes have no scored answer: {missing[:3]}")
    return [by_key[key] for key in sorted(set(eligible))]


def _share(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def eligibility(full: Iterable[Scored], none: Iterable[Scored]) -> frozenset[Key]:
    """`E`: non-abstain probes that are correct under `full` and not correct under `none`."""
    with_context, without = _by_key(full), _by_key(none)
    if set(with_context) != set(without):
        raise CtxError("`full` and `none` must score the same probes")
    return frozenset(
        key
        for key, row in with_context.items()
        if row.category != ABSTAIN
        and row.outcome == Outcome.CORRECT
        and without[key].outcome != Outcome.CORRECT
    )


def recall(rows: Iterable[Scored], eligible: Collection[Key]) -> float | None:
    """Fact recall: probes in `E` that are correct, over |E|."""
    kept = _eligible_rows(rows, eligible)
    return _share(sum(row.outcome == Outcome.CORRECT for row in kept), len(kept))


def corruption_rate(rows: Iterable[Scored], eligible: Collection[Key]) -> float | None:
    """(stale + wrong) / |E|."""
    kept = _eligible_rows(rows, eligible)
    return _share(sum(row.outcome in (Outcome.STALE, Outcome.WRONG) for row in kept), len(kept))


def recall_by_category(
    rows: Iterable[Scored], eligible: Collection[Key]
) -> dict[str, float | None]:
    """Recall for every non-abstain category in `rows`; None where `E` has none of it."""
    materialised = list(rows)
    kept = _eligible_rows(materialised, eligible)
    total = Counter(row.category for row in kept)
    correct = Counter(row.category for row in kept if row.outcome == Outcome.CORRECT)
    categories = sorted({row.category for row in materialised} - {ABSTAIN})
    return {category: _share(correct[category], total[category]) for category in categories}


def false_memory_rate(rows: Iterable[Scored]) -> float | None:
    """Abstain probes answered with `found=true`, over all abstain probes.

    `score` gives an abstain probe `wrong` exactly when `found` was true.
    """
    abstain = [row for row in _by_key(rows).values() if row.category == ABSTAIN]
    return _share(sum(row.outcome == Outcome.WRONG for row in abstain), len(abstain))


def raw_accuracy(rows: Iterable[Scored]) -> float | None:
    """Correct answers over all N probes, abstain probes included."""
    every = _by_key(rows).values()
    return _share(sum(row.outcome == Outcome.CORRECT for row in every), len(every))


def eligible_share(eligible: Collection[Key], probes: int) -> float | None:
    """|E| / N, where N counts every probe."""
    return _share(len(set(eligible)), probes)


def wilson_interval(successes: int, trials: int) -> tuple[float, float] | None:
    """Wilson score interval at 95%, without continuity correction."""
    if not 0 <= successes <= trials:
        raise CtxError(f"need 0 <= successes <= trials: {successes}, {trials}")
    if not trials:
        return None
    share = successes / trials
    spread = _Z95 * _Z95 / trials
    centre = share + spread / 2
    half = _Z95 * math.sqrt(share * (1 - share) / trials + spread / (4 * trials))
    # The ends are exactly 0 and 1 here; rounding would otherwise miss them by about 1e-17.
    low = 0.0 if successes == 0 else (centre - half) / (1 + spread)
    high = 1.0 if successes == trials else (centre + half) / (1 + spread)
    return (low, high)


def paired_bootstrap(
    rows: Iterable[Scored],
    baseline: Iterable[Scored],
    eligible: Collection[Key],
    *,
    resamples: int = RESAMPLES,
    seed: int = SEED,
) -> Difference | None:
    """Recall of `rows` minus recall of `baseline`, resampling whole transcripts.

    Each resample draws transcripts with replacement and pools their eligible probes, so a probe
    keeps both of its answers. None when fewer than 2 transcripts have eligible probes: one
    cluster has no spread, so its interval would claim a certainty that is not there.
    """
    if resamples < 2:
        raise CtxError(f"need at least 2 resamples: {resamples}")
    # Per transcript: (correct minus correct under the baseline, eligible probes).
    clusters: dict[str, tuple[int, int]] = {}
    pairs = zip(_eligible_rows(rows, eligible), _eligible_rows(baseline, eligible), strict=True)
    for row, base in pairs:
        gain, size = clusters.get(row.transcript_id, (0, 0))
        gain += (row.outcome == Outcome.CORRECT) - (base.outcome == Outcome.CORRECT)
        clusters[row.transcript_id] = (gain, size + 1)
    if len(clusters) < 2:
        return None

    groups = [clusters[name] for name in sorted(clusters)]
    rng = random.Random(seed)
    differences = []
    for _ in range(resamples):
        drawn = rng.choices(groups, k=len(groups))
        differences.append(sum(gain for gain, _ in drawn) / sum(size for _, size in drawn))
    # 39 cut points at 2.5% steps: the first and last bound the middle 95%.
    cuts = statistics.quantiles(differences, n=40, method="inclusive")
    estimate = sum(gain for gain, _ in groups) / sum(size for _, size in groups)
    return Difference(estimate, cuts[0], cuts[-1])
