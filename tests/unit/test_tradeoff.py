"""The trade-off table from hand-made runs, and where `publish` puts each tier."""

import json
from pathlib import Path
from typing import Any

import pytest

from ctxlayer.errors import CtxError
from ctxlayer.eval import report

HAIKU = "claude-haiku-5-5"
# compressor: model calls, input tokens, output tokens, latency in transcript "a" and "b"
TIER1 = {
    "truncate_recent": (0, 0, 0, 0.0, 0.0),
    "summary": (1, 10_000, 1_000, 4.0, 6.0),
}
TIER2 = {"extractive": (0, 0, 0, 0.2, 0.4)}
ANSWER_INPUT = {"full": 1100, "none": 100}


def write_run(
    run_dir: Path,
    compressors: dict[str, tuple[int, int, int, float, float]],
    *,
    split: str = "test",
    model: str = HAIKU,
    dataset: str = "data-1",
    prompt: str = "prompt-1",
) -> Path:
    """Two transcripts of 10,000 tokens, two questions each. A packet of 2,000 keeps q1 only."""
    conditions = ["full", "none", *(f"{name}@0.25" for name in compressors)]
    rows = []
    for position, transcript in enumerate(("a", "b")):
        for condition in conditions:
            name, _, budget = condition.partition("@")
            calls, sent, received, *latency = compressors.get(name, (0, 0, 0, 0.0, 0.0))
            compression = {
                "calls": calls,
                "input_tokens": sent,
                "output_tokens": received,
                "latency_s": latency[position],
                "cost_usd_est": 0.0,
            }
            reading = {**compression, "calls": 1, "input_tokens": ANSWER_INPUT.get(condition, 300)}
            for probe in ("q1", "q2"):
                correct = condition == "full" or (bool(budget) and probe == "q1")
                rows.append(
                    {
                        "split": split,
                        "transcript_id": transcript,
                        "condition": condition,
                        "compressor": name if budget else None,
                        "budget": float(budget) if budget else None,
                        "planned_rows": len(conditions) * 4,
                        "source_tokens": 10_000,
                        "context_tokens": {"full": 10_000, "none": 0}.get(condition, 2_000),
                        "over_budget": False,
                        "model": model,
                        "providers": ["claude-code"],
                        "answer_provider": "claude-code",
                        "answer_usage": reading,
                        "compress_usage": compression,
                        "probe_id": probe,
                        "category": "value",
                        "outcome": "correct" if correct else "lost",
                        "found": correct,
                        "answer": "x" if correct else None,
                    }
                )
    config = {
        "split": split,
        "compressors": list(compressors),
        "budgets": [0.25],
        "model": model,
        "dataset_sha256": dataset,
        "prompts_sha256": {"answer.system": prompt, "answer.schema": "schema-1"},
    }
    run_dir.mkdir(parents=True)
    (run_dir / report.MANIFEST_NAME).write_text(json.dumps({"config": config}))
    (run_dir / report.ROWS_NAME).write_text("".join(json.dumps(row) + "\n" for row in rows))
    return run_dir


def published(bench: Path, *, model: str = HAIKU) -> Path:
    """Tier 1 for both splits, and tier 2 for the synthetic one."""
    results = bench / "results"
    write_run(results / "tier1/synthetic", TIER1, model=model)
    write_run(results / "tier1/longmemeval", TIER1, split="longmemeval", model=model)
    write_run(results / "tier2/synthetic", TIER2, model=model)
    return bench


def conditions(data: dict[str, Any], split: str = "synthetic") -> dict[str, Any]:
    return {item["name"]: item for item in data["splits"][split]["conditions"]}


def test_the_merged_table_matches_a_hand_count(tmp_path: Path) -> None:
    found = conditions(report.tradeoff(published(tmp_path)))
    assert list(found) == [
        "truncate_recent@0.25",
        "summary@0.25",
        "extractive@0.25",
        "lingua@0.25",
    ]
    summary = found["summary@0.25"]
    # per transcript 10,000 x $0.10 + 1,000 x $0.50 per million; each turn saves 8,000 x $0.10
    assert summary["cost_usd_per_transcript"] == pytest.approx(0.0015)
    assert summary["break_even_turns"] == pytest.approx(0.003 / 0.0016)
    assert summary["recall"] == 0.5
    assert (summary["size_of_source"], summary["claude_ratio"]) == (0.2, 0.2)
    assert summary["api_latency_s"] == {"median": 5.0, "max": 6.0}
    assert summary["local_latency_s"] is None

    extractive = found["extractive@0.25"]
    assert extractive["local_latency_s"] == {"median": pytest.approx(0.3), "max": 0.4}
    assert extractive["api_latency_s"] is None
    assert (extractive["cost_usd_per_transcript"], extractive["break_even_turns"]) == (0.0, 0.0)
    assert found["truncate_recent@0.25"]["local_latency_s"] is None  # not timed


def test_a_compressor_without_a_result_is_shown_as_not_run(tmp_path: Path) -> None:
    data = report.tradeoff(published(tmp_path))
    assert conditions(data)["lingua@0.25"]["status"] == "not run"
    assert conditions(data, "longmemeval")["extractive@0.25"]["status"] == "not run"
    lines = report.tradeoff_table(data["splits"]["synthetic"]["conditions"])
    (line,) = (line for line in lines if "lingua" in line)
    assert "| not run |" in line


def test_an_unknown_model_has_no_cost(tmp_path: Path) -> None:
    found = conditions(report.tradeoff(published(tmp_path, model="claude-unknown-1")))
    assert found["summary@0.25"]["cost_usd_per_transcript"] is None
    assert found["summary@0.25"]["break_even_turns"] is None
    assert found["extractive@0.25"]["cost_usd_per_transcript"] == 0.0  # no model call to price
    assert found["extractive@0.25"]["break_even_turns"] is None


@pytest.mark.parametrize(
    ("changed", "field"),
    [
        ({"dataset": "data-2"}, "dataset hash"),
        ({"model": "claude-sonnet-5-6"}, "answerer model"),
        ({"prompt": "prompt-2"}, "answer-prompt hash"),
    ],
)
def test_runs_with_other_settings_are_not_merged(
    tmp_path: Path, changed: dict[str, str], field: str
) -> None:
    write_run(tmp_path / "results/tier1/synthetic", TIER1)
    write_run(tmp_path / "results/tier2/synthetic", TIER2, **changed)
    with pytest.raises(CtxError, match=field):
        report.tradeoff(tmp_path)


def test_a_tier_2_run_leaves_the_published_tier_1_bytes_alone(tmp_path: Path) -> None:
    bench = tmp_path / "bench"
    bench.mkdir()
    log = bench / report.TEST_RUNS_NAME
    entry = {"run_id": "one", "split": "test", "event": "start"}  # written before tiers were logged
    log.write_text(json.dumps(entry) + "\n")
    first = write_run(tmp_path / "one", TIER1)
    target = report.publish(first, bench).parent
    assert target == bench / "results/tier1/synthetic"
    before = {path.name: path.read_bytes() for path in target.iterdir()}

    later = {**entry, "run_id": "two", "compressors": ["extractive"]}
    log.write_text(log.read_text() + json.dumps(later) + "\n")
    second = report.publish(write_run(tmp_path / "two", TIER2), bench).parent
    assert second == bench / "results/tier2/synthetic"
    report.publish(first, bench)
    assert {path.name: path.read_bytes() for path in target.iterdir()} == before
    assert json.loads((target / report.JSON_NAME).read_text())["test_runs"]["runs"] == 1
    assert json.loads((second / report.JSON_NAME).read_text())["test_runs"]["runs"] == 2


def test_a_run_that_mixes_the_tiers_is_not_published(tmp_path: Path) -> None:
    mixed = write_run(tmp_path / "mixed", {**TIER1, **TIER2})
    with pytest.raises(CtxError, match="mixes tier 1 and tier 2"):
        report.publish(mixed, tmp_path / "bench")
    assert not (tmp_path / "bench").exists()
