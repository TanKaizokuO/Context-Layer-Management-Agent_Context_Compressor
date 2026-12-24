import json
from pathlib import Path
from typing import Any

import pytest

from ctxlayer.errors import CtxError
from ctxlayer.eval import report

PROBES = [("q1", "value"), ("q2", "decision"), ("q3", "value"), ("q4", "abstain")]
C, L, S, W = "correct", "lost", "stale", "wrong"
# Per condition, the outcomes of q1-q4 in transcript "a", then in transcript "b".
OUTCOMES = {
    "full": [[C, C, C, C], [C, C, L, C]],
    "none": [[L, C, L, C], [L, L, L, W]],
    "truncate_recent@0.25": [[C, L, L, C], [L, L, C, W]],
    "other@0.25": [[C, L, S, W], [C, W, C, C]],
}
# E: a.q1, a.q3 (a.q2 is correct without context), b.q1, b.q2 (b.q3 is not correct under full).
INPUT_TOKENS = {"full": 1100, "none": 100, "truncate_recent@0.25": 350, "other@0.25": 400}


def rows(
    outcomes: dict[str, list[list[str]]] = OUTCOMES,
    *,
    provider: str = "claude-code",
    split: str = "dev",
    answer: str = "an answer",
) -> list[dict[str, Any]]:
    planned = len(outcomes) * 8
    found = []
    for transcript, position in (("a", 0), ("b", 1)):
        for condition, by_transcript in outcomes.items():
            name, _, budget = condition.partition("@")
            compressed = bool(budget)
            usage = {
                "calls": 1,
                "input_tokens": INPUT_TOKENS.get(condition, 500),
                "output_tokens": 10,
                "latency_s": 1.0,
                "cost_usd_est": 0.0,
            }
            for (probe, category), outcome in zip(PROBES, by_transcript[position], strict=True):
                found.append(
                    {
                        "split": split,
                        "transcript_id": transcript,
                        "condition": condition,
                        "compressor": name if compressed else None,
                        "budget": float(budget) if compressed else None,
                        "planned_rows": planned,
                        "source_tokens": 1000,
                        "target_tokens": 250 if compressed else None,
                        "context_tokens": {"full": 1000, "none": 0}.get(condition, 240),
                        "over_budget": condition == "other@0.25" and transcript == "a",
                        "passthrough": False,
                        "warnings": [],
                        "model": "m",
                        "providers": [provider],
                        "answer_provider": provider,
                        "answer_usage": usage,
                        "compress_usage": {**usage, "calls": int(condition == "other@0.25")},
                        "probe_id": probe,
                        "category": category,
                        "outcome": outcome,
                        "found": outcome != L,
                        "answer": answer,
                    }
                )
    return found


def conditions(data: dict[str, Any]) -> dict[str, Any]:
    return {item["name"]: item for item in data["conditions"]}


def test_the_metric_matches_a_hand_count() -> None:
    data = report.build(rows())
    assert (data["eligible"], data["probes"], data["eligible_share"]) == (4, 8, 0.5)
    found = conditions(data)
    assert list(found) == list(OUTCOMES)
    other, recent = found["other@0.25"], found["truncate_recent@0.25"]
    assert (found["full"]["recall"], found["none"]["recall"]) == (1.0, 0.0)
    assert (recent["recall"], recent["correct"], other["recall"]) == (0.25, 1, 0.5)
    assert (recent["corruption"], other["corruption"]) == (0.0, 0.5)  # a.q3 stale, b.q2 wrong
    assert (recent["false_memory"], other["false_memory"]) == (0.5, 0.5)
    assert other["raw_accuracy"] == 4 / 8
    assert (other["size_of_source"], other["over_budget"]) == (0.24, 1)
    assert other["recall_interval"][0] < 0.5 < other["recall_interval"][1]
    assert other["answer_usage"]["calls"] == 2  # per call, not per probe row
    assert other["compress_usage"]["calls"] == 2
    assert data["recall_by_category"]["other@0.25"] == {
        "decision": 0.0,
        "value": pytest.approx(2 / 3),
    }


def test_the_difference_is_against_truncate_recent_at_the_same_budget() -> None:
    found = conditions(report.build(rows()))
    difference = found["other@0.25"]["difference_from_truncate_recent"]
    assert difference["estimate"] == 0.25
    assert difference["measurable"] is False
    assert found["truncate_recent@0.25"]["difference_from_truncate_recent"] is None
    assert found["full"]["difference_from_truncate_recent"] is None
    assert "no measurable difference |" in report.markdown(report.build(rows()))


def test_one_transcript_has_no_interval() -> None:
    one = [row for row in rows() if row["transcript_id"] == "a"]
    one = [{**row, "planned_rows": len(one)} for row in one]
    data = report.build(one)
    assert conditions(data)["other@0.25"]["difference_from_truncate_recent"]["estimate"] is None
    assert "| no interval |" in report.markdown(data)


def test_claude_ratio_uses_the_providers_input_tokens() -> None:
    found = conditions(report.build(rows()))
    assert found["other@0.25"]["claude_ratio"] == pytest.approx((400 - 100) / (1100 - 100))
    assert found["truncate_recent@0.25"]["claude_ratio"] == 0.25
    assert (found["full"]["claude_ratio"], found["none"]["claude_ratio"]) == (1.0, 0.0)
    offline = conditions(report.build(rows(provider="fake")))
    assert offline["other@0.25"]["claude_ratio"] is None


def test_a_fake_report_starts_with_the_watermark() -> None:
    data = report.build(rows(provider="fake"))
    assert next(iter(data)) == "watermark"
    assert report.markdown(data).startswith("FAKE PROVIDER: NOT A RESULT\n")
    real = report.build(rows())
    assert "watermark" not in real
    assert "FAKE" not in report.markdown(real)


def test_one_fake_reply_marks_the_whole_report() -> None:
    mixed = rows()
    mixed[5]["providers"] = ["claude-code", "fake"]
    assert report.markdown(report.build(mixed)).startswith(report.FAKE_WATERMARK)


def test_a_weak_benchmark_opens_with_a_warning() -> None:
    assert report.markdown(report.build(rows())).startswith(
        "**Warning: weak benchmark: |E|/N = 0.50, below 0.8.**"
    )
    every = {"full": [[C] * 4] * 2, "none": [[L, L, L, C]] * 2}
    three = [row for row in rows(every) if row["probe_id"] != "q4"]
    data = report.build([{**row, "planned_rows": len(three)} for row in three])
    assert (data["eligible_share"], data["warnings"]) == (1.0, [])


def test_an_empty_eligible_set_is_not_a_score() -> None:
    nothing = {"full": [[L] * 4] * 2, "none": [[L] * 4] * 2}
    data = report.build(rows(nothing))
    assert conditions(data)["full"]["recall"] is None
    assert "| full | n/a |" in report.markdown(data)


def test_failures_are_listed_without_what_none_cannot_know() -> None:
    failures = report.build(rows())["failures"]
    listed = {(f["condition"], f["transcript_id"], f["probe_id"]): f for f in failures}
    assert listed[("other@0.25", "a", "q3")]["outcome"] == "stale"
    assert listed[("other@0.25", "a", "q3")]["eligible"] is True
    assert listed[("full", "b", "q3")]["eligible"] is False
    assert ("none", "b", "q4") in listed  # a false memory
    assert ("none", "a", "q1") not in listed


def test_model_output_cannot_break_the_table() -> None:
    hostile = "a|b\n\n| c <img src=x> \\| " + "z" * 200
    text = report.markdown(report.build(rows(answer=hostile)))
    line = next(line for line in text.splitlines() if "a\\|b" in line)
    assert "<img" not in line
    assert line.endswith("... |")
    assert line.count("|") - line.count("\\|") == 8


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda found: found[:-1], "incomplete run: 31 of 32 rows"),
        (lambda found: [], "no rows"),
        (lambda found: [{**found[0], "model": "x"}, *found[1:]], "more than one model"),
        (lambda found: [{**found[0], "split": "test"}, *found[1:]], "more than one split"),
        (
            lambda found: [
                {**r, "planned_rows": 16}
                for r in found
                if r["condition"].startswith("other") or r["condition"] == "full"
            ],
            "`full` and `none`",
        ),
    ],
)
def test_rows_that_cannot_be_scored_are_refused(change: Any, message: str) -> None:
    with pytest.raises(CtxError, match=message):
        report.build(change(rows()))


def test_the_report_is_the_same_for_the_same_rows() -> None:
    first, second = report.build(rows()), report.build(json.loads(json.dumps(rows())))
    assert json.dumps(first) == json.dumps(second)
    assert report.markdown(first) == report.markdown(second)


def test_judge_labels_are_counted_per_condition() -> None:
    labels = {C: "correct", L: "declined", S: "stale_or_wrong", W: "stale_or_wrong"}
    who = {"model": "j", "matched": 39, "total": 40}
    judged = [{**row, "judge": who, "judge_label": labels[row["outcome"]]} for row in rows()]
    data = report.build(judged)
    assert (data["judge"]["matched"], data["judge"]["total"]) == (39, 40)
    assert data["judge"]["labels"]["other@0.25"] == {
        "correct": 4,
        "stale_or_wrong": 3,
        "declined": 1,
    }
    text = report.markdown(data)
    assert "agreed with 39 of 40 calibration pairs" in text
    assert "| other@0.25 | 4 | 3 | 1 |" in text
    assert "## Judge" not in report.markdown(report.build(rows()))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"split": "dev"}, "dev split is not published"),
        ({"split": "test", "provider": "fake"}, "fake replies"),
    ],
)
def test_only_live_runs_on_held_out_data_are_published(
    tmp_path: Path, change: dict[str, Any], message: str
) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    lines = "".join(json.dumps(row) + "\n" for row in rows(**change))
    (run_dir / "rows.jsonl").write_text(lines, encoding="utf-8")
    with pytest.raises(CtxError, match=message):
        report.publish(run_dir, tmp_path / "bench")
    assert not (tmp_path / "bench").exists()


def test_test_runs_are_printed_for_the_test_split_only() -> None:
    runs = {"runs": 2, "starts": 3}
    assert report.build(rows(), test_runs=runs)["test_runs"] is None
    data = report.build(rows(split="test"), test_runs=runs)
    assert "- Live test-split runs: 2 (started 3 times)" in report.markdown(data)
