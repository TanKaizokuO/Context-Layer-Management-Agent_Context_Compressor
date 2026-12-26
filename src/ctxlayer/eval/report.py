"""Markdown and JSON reports, computed from the rows of one run (`docs/metric.md`).

The same rows give the same bytes: nothing here reads a clock, a commit or a run id.
"""

from __future__ import annotations

import json
import shutil
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from statistics import median
from typing import Any

from ctxlayer.errors import CtxError
from ctxlayer.eval import longmemeval, pricing, stats
from ctxlayer.eval.judge import LABELS
from ctxlayer.eval.score import Outcome
from ctxlayer.types import Usage

ROWS_NAME = "rows.jsonl"
TEST_RUNS_NAME = "test_runs.jsonl"
MARKDOWN_NAME = "report.md"
JSON_NAME = "report.json"
MANIFEST_NAME = "manifest.json"
# The splits no prompt was tuned on, and the directory under `results/tier<n>/` each goes to.
PUBLISHED = {"test": "synthetic", longmemeval.SPLIT: "longmemeval"}
TIER2_COMPRESSORS = frozenset({"extractive", "lingua"})  # every other compressor is tier 1
TRADEOFF_NAME = "tradeoff"
NOT_RUN = "not run"
FAKE_WATERMARK = "FAKE PROVIDER: NOT A RESULT"
BASELINE = "truncate_recent"
_ANSWER_LIMIT = 120

Row = Mapping[str, Any]


def scored(row: Row) -> stats.Scored:
    return stats.Scored(
        row["transcript_id"], row["probe_id"], row["category"], Outcome(row["outcome"])
    )


def load_rows(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / ROWS_NAME
    try:
        text = path.read_text(encoding="utf-8")
        return [json.loads(line) for line in text.split("\n") if line]
    except (OSError, ValueError) as error:
        raise CtxError(f"cannot read {path}: {error}") from error


def read_test_runs(bench_dir: Path) -> list[dict[str, Any]]:
    """The log of live runs on held-out data: `start`, `stop`, `resume` and `complete` events."""
    path = bench_dir / TEST_RUNS_NAME
    if not path.exists():
        return []
    try:
        lines = [line for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]
        entries = [json.loads(line) for line in lines]
        if not all({"run_id", "split", "event"} <= set(entry) for entry in entries):
            raise ValueError("an entry lacks its run_id, split or event")
    except (OSError, ValueError, TypeError) as error:
        raise CtxError(f"cannot read {path}: {error}") from error
    return entries


def tier_of(compressors: Iterable[str | None]) -> int:
    return 2 if TIER2_COMPRESSORS.intersection(compressors) else 1


def count_test_runs(bench_dir: Path, split: str, tier: int = 1) -> dict[str, int]:
    """Live runs of `split` so far, and how often they were started (resumes included).

    Counts the runs up to `tier`: a tier 1 report keeps its count when tier 2 is run later, and
    tier 2 counts every run. An entry that names no compressors is from tier 1.
    """
    events = Counter(
        entry["event"]
        for entry in read_test_runs(bench_dir)
        if entry["split"] == split and tier_of(entry.get("compressors", ())) <= tier
    )
    return {"runs": events["start"], "starts": events["start"] + events["resume"]}


def _calls(rows: Sequence[Row]) -> list[Row]:
    """One row per (transcript, condition): per-call figures repeat on every probe row."""
    first: dict[tuple[str, str], Row] = {}
    for row in rows:
        first.setdefault((row["transcript_id"], row["condition"]), row)
    return list(first.values())


def _claude_ratio(
    condition: Sequence[Row], full: Sequence[Row], none: Sequence[Row]
) -> float | None:
    """(condition - none) / (full - none) in the provider's input tokens. Live rows only."""
    if any(row["answer_provider"] != "claude-code" for row in (*condition, *full, *none)):
        return None
    totals = [
        sum(row["answer_usage"]["input_tokens"] for row in rows) for rows in (condition, full, none)
    ]
    span = totals[1] - totals[2]
    return (totals[0] - totals[2]) / span if span > 0 else None


def _usage(calls: Sequence[Row], key: str) -> dict[str, Any]:
    total = sum((Usage.from_dict(row[key]) for row in calls), Usage())
    return total.to_dict()


def _judge(by_condition: Mapping[str, Sequence[Row]]) -> dict[str, Any]:
    """Which judge labelled the rows, how well it was calibrated, and its labels."""
    counts = {
        name: Counter(row["judge_label"] for row in group) for name, group in by_condition.items()
    }
    return {
        **by_condition["full"][0]["judge"],
        "labels": {
            name: {label: found[label] for label in LABELS} for name, found in counts.items()
        },
    }


def _by_condition(rows: Sequence[Row]) -> dict[str, list[Row]]:
    grouped: dict[str, list[Row]] = {}
    for row in rows:
        grouped.setdefault(row["condition"], []).append(row)
    return grouped


def build(rows: Sequence[Row], *, test_runs: Mapping[str, int] | None = None) -> dict[str, Any]:
    """The report as data. Refuses rows of a run that did not finish."""
    if not rows:
        raise CtxError("no rows to report")
    planned = rows[0]["planned_rows"]
    if len(rows) != planned:
        raise CtxError(
            f"incomplete run: {len(rows)} of {planned} rows; run the same bench run again"
        )
    for field in ("split", "model", "planned_rows"):
        if len({row[field] for row in rows}) != 1:
            raise CtxError(f"rows mix more than one {field}")

    by_condition = _by_condition(rows)
    if not {"full", "none"} <= set(by_condition):
        raise CtxError("rows need the `full` and `none` conditions")
    answers = {name: [scored(row) for row in group] for name, group in by_condition.items()}
    calls = {name: _calls(group) for name, group in by_condition.items()}
    eligible = stats.eligibility(answers["full"], answers["none"])
    probes = len(answers["full"])
    share = stats.eligible_share(eligible, probes)

    conditions = []
    by_category = {}
    for name, group in by_condition.items():
        compressor, budget = group[0]["compressor"], group[0]["budget"]
        recall = stats.recall(answers[name], eligible)
        correct = sum(s.key in eligible and s.outcome == Outcome.CORRECT for s in answers[name])
        interval = stats.wilson_interval(correct, len(eligible))
        source = sum(row["source_tokens"] for row in calls[name])

        difference: dict[str, Any] | None = None
        baseline = f"{BASELINE}@{budget:g}" if budget is not None else None
        if baseline is not None and compressor != BASELINE and baseline in answers:
            measured = stats.paired_bootstrap(answers[name], answers[baseline], eligible)
            difference = (
                {"estimate": None, "low": None, "high": None, "measurable": False}
                if measured is None
                else {**asdict(measured), "measurable": measured.measurable}
            )

        conditions.append(
            {
                "name": name,
                "compressor": compressor,
                "budget": budget,
                "correct": correct,
                "recall": recall,
                "recall_interval": None if interval is None else list(interval),
                "difference_from_truncate_recent": difference,
                "corruption": stats.corruption_rate(answers[name], eligible),
                "false_memory": stats.false_memory_rate(answers[name]),
                "raw_accuracy": stats.raw_accuracy(answers[name]),
                "size_of_source": (
                    sum(row["context_tokens"] for row in calls[name]) / source if source else None
                ),
                "over_budget": sum(row["over_budget"] for row in calls[name]),
                "claude_ratio": _claude_ratio(calls[name], calls["full"], calls["none"]),
                "answer_usage": _usage(calls[name], "answer_usage"),
                "compress_usage": _usage(calls[name], "compress_usage"),
            }
        )
        by_category[name] = stats.recall_by_category(answers[name], eligible)

    # Every answer that is not correct, except what `none` cannot know.
    failures = [
        {
            "condition": row["condition"],
            "transcript_id": row["transcript_id"],
            "probe_id": row["probe_id"],
            "category": row["category"],
            "outcome": row["outcome"],
            "eligible": (row["transcript_id"], row["probe_id"]) in eligible,
            "answer": row["answer"],
        }
        for group in by_condition.values()
        for row in group
        if row["outcome"] != Outcome.CORRECT
        and not (row["condition"] == "none" and row["outcome"] == Outcome.LOST)
    ]

    warnings = []
    if share is None or share < stats.WEAK_BENCHMARK_BELOW:
        warnings.append(
            f"weak benchmark: |E|/N = {share or 0:.2f}, below {stats.WEAK_BENCHMARK_BELOW}"
        )
    fake = any("fake" in row["providers"] for row in rows)
    split = rows[0]["split"]
    return {
        **({"watermark": FAKE_WATERMARK} if fake else {}),
        "warnings": warnings,
        "split": split,
        "model": rows[0]["model"],
        "transcripts": len({row["transcript_id"] for row in rows}),
        "probes": probes,
        "eligible": len(eligible),
        "eligible_share": share,
        "test_runs": dict(test_runs) if split in PUBLISHED and test_runs is not None else None,
        **({"judge": _judge(by_condition)} if "judge" in rows[0] else {}),
        "conditions": conditions,
        "recall_by_category": by_category,
        "failures": failures,
    }


def _number(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def _difference(found: Mapping[str, Any] | None) -> str:
    if found is None:
        return "-"
    if found["estimate"] is None:
        return "no interval"
    text = f"{found['estimate']:+.2f} [{found['low']:+.2f}, {found['high']:+.2f}]"
    return text if found["measurable"] else f"{text}, no measurable difference"


def one_cell(value: str | None) -> str:
    """Model output as one harmless table cell."""
    if value is None:
        return "(no entry)"
    text = " ".join(value.split()).replace("\\", "\\\\").replace("|", "\\|").replace("<", "&lt;")
    return text if len(text) <= _ANSWER_LIMIT else f"{text[:_ANSWER_LIMIT]}..."


def markdown_table(header: Sequence[str], body: Sequence[Sequence[str]]) -> list[str]:
    lines = [header, ["---"] * len(header), *body]
    return ["| " + " | ".join(line) + " |" for line in lines]


def markdown(data: Mapping[str, Any]) -> str:
    conditions = data["conditions"]
    lines = []
    if "watermark" in data:
        lines += [data["watermark"], ""]
    for warning in data["warnings"]:
        lines += [f"**Warning: {warning}.**", ""]
    lines += [
        "# Benchmark report",
        "",
        f"- Split: {data['split']} ({data['transcripts']} transcripts, {data['probes']} probes)",
        f"- Answerer model: {data['model']}",
        f"- Eligible set E: {data['eligible']} of {data['probes']} probes "
        f"(|E|/N = {_number(data['eligible_share'])})",
    ]
    if data["test_runs"] is not None:
        runs = data["test_runs"]
        lines.append(
            f"- Live {data['split']}-split runs: {runs['runs']} (started {runs['starts']} times)"
        )

    results = []
    for item in conditions:
        interval = item["recall_interval"]
        span = "" if interval is None else f" [{interval[0]:.2f}, {interval[1]:.2f}]"
        results.append(
            [
                item["name"],
                _number(item["recall"]) + span,
                _difference(item["difference_from_truncate_recent"]),
                _number(item["corruption"]),
                _number(item["false_memory"]),
                _number(item["raw_accuracy"]),
                _number(item["size_of_source"]),
                str(item["over_budget"]),
            ]
        )
    lines += ["", "## Results", ""]
    lines += markdown_table(
        [
            "Condition",
            "Fact recall (95% Wilson)",
            "Minus truncate_recent (95% bootstrap)",
            "Corruption",
            "False memory",
            "Raw accuracy",
            "Size / source",
            "Over budget",
        ],
        results,
    )
    lines += [
        "",
        "`full` and `none` define E, so their recall is 1 and 0 by construction. "
        "Sizes are benchmark token counts, a proxy for Claude's tokenizer.",
    ]

    names = [item["name"] for item in conditions]
    categories = sorted({c for found in data["recall_by_category"].values() for c in found})
    lines += ["", "## Recall by category", ""]
    lines += markdown_table(
        ["Category", *names],
        [
            [c, *(_number(data["recall_by_category"][name].get(c)) for name in names)]
            for c in categories
        ],
    )

    if "judge" in data:
        judge = data["judge"]
        lines += [
            "",
            "## Judge",
            "",
            f"{judge['model']} labelled every answer without seeing its condition. It agreed with "
            f"{judge['matched']} of {judge['total']} calibration pairs. `stale_or_wrong` counts as "
            "corruption and `declined` as lost. An answer given as not found is always lost.",
            "",
        ]
        lines += markdown_table(
            ["Condition", *LABELS],
            [
                [name, *(str(found[label]) for label in LABELS)]
                for name, found in judge["labels"].items()
            ],
        )

    lines += [
        "",
        "## Model use",
        "",
        "What producing each condition takes: a reply that two conditions share from a cassette "
        "counts in both.",
        "",
    ]
    lines += markdown_table(
        [
            "Condition",
            "Answer calls",
            "Answer input / output tokens",
            "Compression calls",
            "Compression input / output tokens",
            "ratio_claude",
        ],
        [
            [
                item["name"],
                str(item["answer_usage"]["calls"]),
                f"{item['answer_usage']['input_tokens']} / {item['answer_usage']['output_tokens']}",
                str(item["compress_usage"]["calls"]),
                f"{item['compress_usage']['input_tokens']} / "
                f"{item['compress_usage']['output_tokens']}",
                _number(item["claude_ratio"]),
            ]
            for item in conditions
        ],
    )

    lines += ["", "## Failures", "", "Every answer that is not correct, without `none`'s losses."]
    lines.append("")
    if data["failures"]:
        lines += markdown_table(
            ["Condition", "Transcript", "Probe", "Category", "Outcome", "In E", "Answer"],
            [
                [
                    f["condition"],
                    f["transcript_id"],
                    f["probe_id"],
                    f["category"],
                    f["outcome"],
                    "yes" if f["eligible"] else "no",
                    one_cell(f["answer"]),
                ]
                for f in data["failures"]
            ],
        )
    else:
        lines.append("None.")
    lines += [
        "",
        "## Limits",
        "",
        "The questions come from LongMemEval's oracle file, which has fewer distractors than its "
        "other files. The same model family compresses, answers and judges."
        if data["split"] == longmemeval.SPLIT
        else "An LLM wrote the synthetic data, and the same model family compresses and answers.",
    ]
    return "\n".join(lines) + "\n"


def write(run_dir: Path, bench_dir: Path) -> Path:
    """Write `report.md` and `report.json` next to the rows. Returns the Markdown path."""
    rows = load_rows(run_dir)
    runs = None
    if rows:
        tier = tier_of(row["compressor"] for row in rows)
        runs = count_test_runs(bench_dir, rows[0]["split"], tier)
    data = build(rows, test_runs=runs)
    (run_dir / JSON_NAME).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    path = run_dir / MARKDOWN_NAME
    path.write_text(markdown(data), encoding="utf-8")
    return path


def publish(run_dir: Path, bench_dir: Path) -> Path:
    """Copy a finished run to `results/tier1/` or `tier2/` and write its report there.

    Returns the report's path.
    """
    rows = load_rows(run_dir)
    data = build(rows)
    if "watermark" in data:
        raise CtxError(f"{run_dir} has fake replies: not a result, so not published")
    if data["split"] not in PUBLISHED:
        raise CtxError(f"the {data['split']} split is not published")
    used = {row["compressor"] for row in rows if row["compressor"] is not None}
    tier = tier_of(used)
    if tier == 2 and used - TIER2_COMPRESSORS:
        raise CtxError(f"{run_dir} mixes tier 1 and tier 2 compressors, so it is not published")
    target = bench_dir / "results" / f"tier{tier}" / PUBLISHED[data["split"]]
    target.mkdir(parents=True, exist_ok=True)
    try:
        for name in (MANIFEST_NAME, ROWS_NAME):
            shutil.copyfile(run_dir / name, target / name)
    except OSError as error:
        raise CtxError(f"cannot publish {run_dir}: {error}") from error
    return write(target, bench_dir)


# The trade-off table: tier 1 and tier 2 side by side

# What two runs must share before their rows go into one table: name, key in the manifest's config.
# The judge keys are absent, so equal, on the split that code scores.
_SHARED = (
    ("dataset hash", ("dataset_sha256",)),
    ("answerer model", ("model",)),
    ("answer-prompt hash", ("prompts_sha256", "answer.system")),
    ("answer-prompt hash", ("prompts_sha256", "answer.schema")),
    ("judge model", ("judge", "model")),
    ("judge-prompt hash", ("judge", "prompt_sha256")),
)
_SPLIT_TITLES = {"synthetic": "Synthetic transcripts", "longmemeval": "LongMemEval subset"}
_TRADEOFF_HEADER = (
    "Condition",
    "Size / source",
    "ratio_claude",
    "Fact recall (95% Wilson)",
    "Corruption",
    "Local latency, median / max (s)",
    "API latency, median / max (s)",
    "Model calls",
    "Compression cost per transcript (USD)",
    "Break-even turns",
)


def _read_published(run_dir: Path) -> tuple[Mapping[str, Any], list[dict[str, Any]]]:
    """The settings and rows of a finished live run."""
    path = run_dir / MANIFEST_NAME
    try:
        config = json.loads(path.read_text(encoding="utf-8"))["config"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CtxError(f"cannot read {path}: {error}") from error
    rows = load_rows(run_dir)
    if not rows or len(rows) != rows[0]["planned_rows"]:
        raise CtxError(f"{run_dir} holds an incomplete run")
    if any("fake" in row["providers"] for row in rows):
        raise CtxError(f"{run_dir} has fake replies: not a result")
    return config, rows


def _setting(config: Mapping[str, Any], keys: Sequence[str]) -> Any:
    value: Any = config
    for key in keys:
        value = value.get(key) if isinstance(value, Mapping) else None
    return value


def _trade_off_condition(
    group: Sequence[Row],
    full: Sequence[Row],
    none: Sequence[Row],
    eligible: frozenset[tuple[str, str]],
    model: str,
) -> dict[str, Any]:
    """The figures of one compressor at one budget. `model` compresses and reads the packet."""
    calls = _calls(group)
    answers = [scored(row) for row in group]
    correct = sum(s.key in eligible and s.outcome == Outcome.CORRECT for s in answers)
    interval = stats.wilson_interval(correct, len(eligible))
    source = sum(row["source_tokens"] for row in calls)

    usages = [Usage.from_dict(row["compress_usage"]) for row in calls]
    used = sum(usages, Usage())
    api = used.calls > 0
    # A packet that needed no compressing has no call and no time.
    times = [u.latency_s for u in usages if (u.calls if api else u.latency_s > 0)]
    latency = {"median": median(times), "max": max(times)} if times else None

    costs = [
        pricing.cost_usd(model, u.input_tokens, u.output_tokens, u.calls) if u.calls else 0.0
        for u in usages
    ]
    known = [cost for cost in costs if cost is not None]
    cost = sum(known) if len(known) == len(costs) else None
    saved: float | None = 0.0
    for row in calls:
        before = pricing.cost_usd(model, row["source_tokens"], 0)
        after = pricing.cost_usd(model, row["context_tokens"], 0)
        saved = None if saved is None or before is None or after is None else saved + before - after

    return {
        "size_of_source": sum(row["context_tokens"] for row in calls) / source if source else None,
        "claude_ratio": _claude_ratio(calls, _calls(full), _calls(none)),
        "recall": stats.recall(answers, eligible),
        "recall_interval": None if interval is None else list(interval),
        "corruption": stats.corruption_rate(answers, eligible),
        "local_latency_s": None if api else latency,
        "api_latency_s": latency if api else None,
        "compression_calls": used.calls,
        "cost_usd_per_transcript": None if cost is None else cost / len(calls),
        "break_even_turns": pricing.break_even_turns(cost, saved),
    }


def tradeoff(bench_dir: Path) -> dict[str, Any]:
    """Tier 1 and tier 2 rows as one table per split. `full`, `none` and so E are tier 1's."""
    splits = {}
    for split, name in PUBLISHED.items():
        config, rows = _read_published(bench_dir / "results" / "tier1" / name)
        grouped = _by_condition(rows)
        full, none = grouped["full"], grouped["none"]
        second = bench_dir / "results" / "tier2" / name
        if second.exists():
            other, more = _read_published(second)
            for field, keys in _SHARED:
                if _setting(config, keys) != _setting(other, keys):
                    raise CtxError(
                        f"{name}: tier 1 and tier 2 differ in {field} "
                        f"(config.{'.'.join(keys)}), so they are not merged"
                    )
            grouped |= {
                condition: group
                for condition, group in _by_condition(more).items()
                if group[0]["compressor"] in TIER2_COMPRESSORS
            }
        eligible = stats.eligibility([scored(r) for r in full], [scored(r) for r in none])

        conditions: list[dict[str, Any]] = []
        for compressor in dict.fromkeys([*config["compressors"], *sorted(TIER2_COMPRESSORS)]):
            for budget in config["budgets"]:
                condition = f"{compressor}@{budget:g}"
                found = grouped.get(condition)
                head = {"name": condition, "compressor": compressor, "budget": budget}
                if found is None:
                    conditions.append({**head, "status": NOT_RUN})
                    continue
                figures = _trade_off_condition(found, full, none, eligible, config["model"])
                conditions.append({**head, "status": "run", **figures})
        splits[name] = {
            "model": config["model"],
            "dataset_sha256": config["dataset_sha256"],
            "probes": len(full),
            "eligible": len(eligible),
            "test_runs": count_test_runs(bench_dir, split, tier=2),
            "tier1_test_runs": count_test_runs(bench_dir, split),
            "conditions": conditions,
        }
    prices = {"source_url": pricing.SOURCE_URL, "read_on": pricing.READ_ON}
    return {"prices": prices, "splits": splits}


def _latency(found: Mapping[str, float] | None, other_kind: bool) -> str:
    if found is None:
        return "-" if other_kind else "n/a"
    return f"{found['median']:.2f} / {found['max']:.2f}"


def tradeoff_table(conditions: Sequence[Mapping[str, Any]]) -> list[str]:
    """The Markdown table of one split. The README and `docs/benchmark.md` hold the same lines."""
    body = []
    for item in conditions:
        if item["status"] == NOT_RUN:
            blank = ["-"] * len(_TRADEOFF_HEADER)
            blank[0], blank[3] = item["name"], NOT_RUN
            body.append(blank)
            continue
        interval = item["recall_interval"]
        span = "" if interval is None else f" [{interval[0]:.2f}, {interval[1]:.2f}]"
        api = item["compression_calls"] > 0
        cost, turns = item["cost_usd_per_transcript"], item["break_even_turns"]
        body.append(
            [
                item["name"],
                _number(item["size_of_source"]),
                _number(item["claude_ratio"]),
                _number(item["recall"]) + span,
                _number(item["corruption"]),
                _latency(item["local_latency_s"], api),
                _latency(item["api_latency_s"], not api),
                str(item["compression_calls"]),
                "n/a" if cost is None else f"{cost:.4f}",
                "n/a" if turns is None else f"{turns:.1f}",
            ]
        )
    return markdown_table(_TRADEOFF_HEADER, body)


def tradeoff_markdown(data: Mapping[str, Any]) -> str:
    lines = ["# Trade-off table"]
    for name, split in data["splits"].items():
        runs, first = split["test_runs"], split["tier1_test_runs"]
        lines += [
            "",
            f"## {_SPLIT_TITLES[name]}",
            "",
            f"{split['eligible']} of {split['probes']} questions are eligible. Model: "
            f"{split['model']}. Live runs on this split, all compressors: {runs['runs']} "
            f"(started {runs['starts']} times). The count in the tier 1 report, {first['runs']}, "
            "holds only the runs without `extractive` or `lingua`.",
            "",
            *tradeoff_table(split["conditions"]),
        ]
    prices = data["prices"]
    lines += [
        "",
        "## How to read it",
        "",
        f"- Cost is an estimate from the list prices ({prices['source_url']}, read "
        f"{prices['read_on']}), not a bill. `n/a`: the model is not in the price table.",
        "- Break-even turns = compression cost / (tokens saved x input price per token): the "
        "number of later requests that must send the packet instead of the source before "
        "compressing has paid for itself. It ignores prompt caching. Cached input is cheaper, so "
        "with caching the real break-even comes later. 0.0: compressing cost nothing. `n/a`: a "
        "price is unknown or nothing was saved.",
        "- Local latency is elapsed compute time on the machine that ran the benchmark, without "
        "model loading. API latency includes the network. The two are not comparable. `n/a`: not "
        "timed.",
        "- Sizes and saved tokens are benchmark token counts, a proxy for Claude's tokenizer.",
    ]
    return "\n".join(lines) + "\n"


def write_tradeoff(bench_dir: Path) -> Path:
    """Write `tradeoff.json` and `tradeoff.md` to `results/tier2/`. Returns the Markdown path."""
    data = tradeoff(bench_dir)
    target = bench_dir / "results" / "tier2"
    target.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2) + "\n"
    (target / f"{TRADEOFF_NAME}.json").write_text(text, encoding="utf-8")
    path = target / f"{TRADEOFF_NAME}.md"
    path.write_text(tradeoff_markdown(data), encoding="utf-8")
    return path
