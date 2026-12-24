"""Markdown and JSON reports, computed from the rows of one run (`docs/metric.md`).

The same rows give the same bytes: nothing here reads a clock, a commit or a run id.
"""

from __future__ import annotations

import json
import shutil
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ctxlayer.errors import CtxError
from ctxlayer.eval import longmemeval, stats
from ctxlayer.eval.judge import LABELS
from ctxlayer.eval.score import Outcome
from ctxlayer.types import Usage

ROWS_NAME = "rows.jsonl"
TEST_RUNS_NAME = "test_runs.jsonl"
MARKDOWN_NAME = "report.md"
JSON_NAME = "report.json"
MANIFEST_NAME = "manifest.json"
# The splits no prompt was tuned on, and the directory under `results/tier1/` each goes to.
PUBLISHED = {"test": "synthetic", longmemeval.SPLIT: "longmemeval"}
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


def count_test_runs(bench_dir: Path, split: str) -> dict[str, int]:
    """Live runs of `split` so far, and how often they were started (resumes included)."""
    events = Counter(
        entry["event"] for entry in read_test_runs(bench_dir) if entry["split"] == split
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

    by_condition: dict[str, list[Row]] = {}
    for row in rows:
        by_condition.setdefault(row["condition"], []).append(row)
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


def _cell(value: str | None) -> str:
    """Model output as one harmless table cell."""
    if value is None:
        return "(no entry)"
    text = " ".join(value.split()).replace("\\", "\\\\").replace("|", "\\|").replace("<", "&lt;")
    return text if len(text) <= _ANSWER_LIMIT else f"{text[:_ANSWER_LIMIT]}..."


def _table(header: Sequence[str], body: Sequence[Sequence[str]]) -> list[str]:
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
    lines += _table(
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
    lines += _table(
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
        lines += _table(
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
    lines += _table(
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
        lines += _table(
            ["Condition", "Transcript", "Probe", "Category", "Outcome", "In E", "Answer"],
            [
                [
                    f["condition"],
                    f["transcript_id"],
                    f["probe_id"],
                    f["category"],
                    f["outcome"],
                    "yes" if f["eligible"] else "no",
                    _cell(f["answer"]),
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
    runs = count_test_runs(bench_dir, rows[0]["split"]) if rows else None
    data = build(rows, test_runs=runs)
    (run_dir / JSON_NAME).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    path = run_dir / MARKDOWN_NAME
    path.write_text(markdown(data), encoding="utf-8")
    return path


def publish(run_dir: Path, bench_dir: Path) -> Path:
    """Copy a finished run to `results/tier1/` and write its report there. Returns its path."""
    data = build(load_rows(run_dir))
    if "watermark" in data:
        raise CtxError(f"{run_dir} has fake replies: not a result, so not published")
    if data["split"] not in PUBLISHED:
        raise CtxError(f"the {data['split']} split is not published")
    target = bench_dir / "results" / "tier1" / PUBLISHED[data["split"]]
    target.mkdir(parents=True, exist_ok=True)
    try:
        for name in (MANIFEST_NAME, ROWS_NAME):
            shutil.copyfile(run_dir / name, target / name)
    except OSError as error:
        raise CtxError(f"cannot publish {run_dir}: {error}") from error
    return write(target, bench_dir)
