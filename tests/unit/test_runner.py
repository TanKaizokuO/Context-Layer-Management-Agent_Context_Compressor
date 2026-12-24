import json
import shutil
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from ctxlayer.compressors import base
from ctxlayer.errors import CallBudgetExceeded, CtxError, DatasetError, QuotaError
from ctxlayer.eval import report, runner
from ctxlayer.providers.base import ModelRequest, ModelResponse
from ctxlayer.providers.fake import FakeProvider
from ctxlayer.tokens import HeuristicCounter
from ctxlayer.types import Budget, Transcript, Usage

BENCH = Path(__file__).resolve().parents[2] / "bench"
COUNTER = HeuristicCounter()
BASELINES = ("truncate_recent", "random_turns")
DEV_CALLS = 12  # 3 transcripts x (full, none, 2 compressors at 1 budget)


def config(**changes: Any) -> runner.RunConfig:
    return replace(runner.RunConfig("dev", BASELINES, (0.25,), "fake"), **changes)


class Live:
    """A provider the runner must treat as live. It answers offline, through the lookup."""

    name = "claude-code"

    def __init__(self, plan: runner.Plan, stop_after: int | None = None) -> None:
        self.reply = runner.lookup_answerer(plan)
        self.stop_after = stop_after
        self.requests: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        if self.stop_after is not None and len(self.requests) >= self.stop_after:
            raise QuotaError("usage limit reached, resets at 18:00")
        self.requests.append(request)
        data = dict(self.reply(request))
        usage = Usage(calls=1, input_tokens=COUNTER.count(request.prompt), output_tokens=1)
        return ModelResponse(json.dumps(data), data, usage, request.model, self.name)


def execute(
    tmp_path: Path, plan: runner.Plan, inner: Any, bench: Path | None = None, **options: Any
) -> runner.RunResult:
    if bench is None:
        # A live run writes its cassettes under the bench directory: never the real one.
        bench = tmp_path / "bench"
        bench.mkdir(exist_ok=True)
    return runner.run(
        plan,
        inner=inner,
        counter=COUNTER,
        bench_dir=bench,
        results_dir=tmp_path / "results",
        echo=lambda line: None,
        **options,
    )


def fake(plan: runner.Plan) -> FakeProvider:
    return FakeProvider(runner.lookup_answerer(plan))


def plan_for(**changes: Any) -> runner.Plan:
    return runner.build_plan(config(**changes), BENCH, COUNTER)


@pytest.mark.parametrize(
    ("changes", "transcripts", "conditions", "calls"),
    [
        ({}, 3, 4, 12),
        ({"budgets": (0.25, 0.1)}, 3, 6, 18),
        ({"split": "test"}, 5, 4, 20),
        ({"compressors": ("truncate_recent",)}, 3, 3, 9),
    ],
)
def test_the_plan_counts_one_call_per_transcript_and_condition(
    changes: dict[str, Any], transcripts: int, conditions: int, calls: int
) -> None:
    plan = plan_for(**changes)
    assert (len(plan.items), len(plan.conditions)) == (transcripts, conditions)
    assert (plan.expected_calls, plan.compression_calls) == (calls, 0)
    assert plan.rows == transcripts * conditions * 10
    assert f"expected model calls: {calls} " in plan.describe()[1]


@pytest.mark.parametrize(
    "changes",
    [
        {"split": "train"},
        {"provider": "other"},
        {"compressors": ()},
        {"compressors": ("nope",)},
        {"compressors": ("random_turns", "random_turns")},
        {"budgets": ()},
        {"budgets": (0.25, 0.25)},
        {"budgets": (1.0,)},
        {"budgets": (0.0,)},
    ],
)
def test_bad_settings_are_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(CtxError):
        config(**changes)


def test_changed_benchmark_data_is_refused(tmp_path: Path) -> None:
    bench = tmp_path / "bench"
    shutil.copytree(BENCH / "scenarios", bench / "scenarios")
    shutil.copy(BENCH / "FROZEN.json", bench)
    changed = bench / "scenarios/dev/dev-crm-postgres-move.json"
    changed.write_text(changed.read_text() + "\n")
    with pytest.raises(DatasetError, match="FROZEN"):
        runner.build_plan(config(), bench, COUNTER)


def test_the_whole_pipeline_runs_offline_and_full_keeps_everything(tmp_path: Path) -> None:
    committed = sorted((BENCH / "cassettes").glob("*"))
    plan = plan_for()
    provider = fake(plan)
    result = execute(tmp_path, plan, provider, max_calls=0)  # fake calls are not live calls
    assert result.calls == len(provider.requests) == DEV_CALLS
    rows = report.load_rows(result.run_dir)
    assert len(rows) == plan.rows == 120
    assert all(row["outcome"] == "correct" for row in rows if row["condition"] == "full")
    data = report.build(rows)
    found = {item["name"]: item for item in data["conditions"]}
    assert (found["full"]["recall"], found["none"]["recall"]) == (1.0, 0.0)
    assert (data["eligible"], data["probes"]) == (27, 30)
    assert 0 < found["truncate_recent@0.25"]["recall"] < 1
    assert data["watermark"] == report.FAKE_WATERMARK
    assert sorted((BENCH / "cassettes").glob("*")) == committed
    assert len(list((result.run_dir / "cassettes").glob("*.json"))) == DEV_CALLS
    manifest = json.loads((result.run_dir / "manifest.json").read_text())
    assert manifest["complete"] is True
    assert (manifest["expected_calls"], manifest["planned_rows"]) == (DEV_CALLS, 120)
    assert manifest["config"]["dataset_sha256"] == plan.dataset_sha256
    assert {"answer.system", "answer.schema"} <= set(manifest["config"]["prompts_sha256"])
    assert manifest["models"] == {"answerer": "claude-haiku-5-5", "compressor": "claude-haiku-5-5"}
    assert {"provider", "seed"} <= set(manifest["config"])
    assert {"cli_version", "git_commit", "ctxlayer_version"} <= set(manifest)


def test_fake_replies_stay_out_of_the_shared_cassettes(tmp_path: Path) -> None:
    plan = plan_for()
    provider = fake(plan)
    with pytest.raises(CtxError, match="fake replies must not go into"):
        execute(tmp_path, plan, provider, cassette_dir=tmp_path / "bench/cassettes")
    assert provider.requests == []


@pytest.mark.parametrize("max_calls", [0, DEV_CALLS - 1])
def test_the_call_cap_stops_before_the_first_call(tmp_path: Path, max_calls: int) -> None:
    plan = plan_for(provider="claude-code")
    provider = Live(plan)
    with pytest.raises(CallBudgetExceeded, match=f"expects {DEV_CALLS} model calls"):
        execute(tmp_path, plan, provider, max_calls=max_calls)
    assert provider.requests == []
    assert not (tmp_path / "results").exists()


def test_a_live_run_needs_a_cap(tmp_path: Path) -> None:
    plan = plan_for(provider="claude-code")
    provider = Live(plan)
    with pytest.raises(CtxError, match="--max-calls"):
        execute(tmp_path, plan, provider)
    assert provider.requests == []


def test_any_provider_but_the_fake_counts_as_live(tmp_path: Path) -> None:
    plan = plan_for()  # says "fake", but the object given is not
    with pytest.raises(CtxError, match="--max-calls"):
        execute(tmp_path, plan, Live(plan))


def test_a_live_retry_counts_against_the_cap(tmp_path: Path) -> None:
    class Retrying(Live):
        on_retry: Callable[[], None] | None = None

        def complete(self, request: ModelRequest) -> ModelResponse:
            if len(self.requests) == 3:
                assert self.on_retry is not None
                self.on_retry()
            return super().complete(request)

    plan = plan_for(provider="claude-code")
    provider = Retrying(plan)
    with pytest.raises(CallBudgetExceeded, match="call cap reached"):
        execute(tmp_path, plan, provider, max_calls=DEV_CALLS)
    assert len(provider.requests) == DEV_CALLS - 1


@pytest.mark.parametrize("stop_after", [0, 1, 5, DEV_CALLS - 1])
def test_a_resumed_run_makes_no_duplicate_calls(tmp_path: Path, stop_after: int) -> None:
    plan = plan_for(provider="claude-code")
    first = Live(plan, stop_after=stop_after)
    with pytest.raises(QuotaError, match="18:00"):
        execute(tmp_path, plan, first, max_calls=DEV_CALLS)
    (run_dir,) = (tmp_path / "results").iterdir()
    assert json.loads((run_dir / "manifest.json").read_text())["complete"] is False
    with pytest.raises(CtxError, match="incomplete run|no rows"):
        report.build(report.load_rows(run_dir))

    second = Live(plan)
    result = execute(tmp_path, plan, second, max_calls=DEV_CALLS)
    assert result.run_dir == run_dir
    assert result.calls == len(second.requests) == DEV_CALLS - stop_after
    prompts = [request.prompt for request in first.requests + second.requests]
    assert len(prompts) == len(set(prompts)) == DEV_CALLS

    third = Live(plan)
    assert execute(tmp_path, plan, third, max_calls=DEV_CALLS).calls == 0
    assert third.requests == []

    # The resumed rows are those of a run that was never stopped.
    straight = tmp_path / "straight"
    straight.mkdir()
    whole = execute(straight, plan, Live(plan), max_calls=DEV_CALLS)
    assert (run_dir / "rows.jsonl").read_bytes() == (whole.run_dir / "rows.jsonl").read_bytes()


def test_replay_reads_the_cassettes_and_gives_the_same_report(tmp_path: Path) -> None:
    live_plan = plan_for(provider="claude-code")
    live = execute(tmp_path, live_plan, Live(live_plan), max_calls=DEV_CALLS)
    replayed = execute(tmp_path, plan_for(provider="replay"), None)
    assert (replayed.calls, replayed.run_dir == live.run_dir) == (0, False)
    bench = tmp_path / "bench"
    assert report.write(live.run_dir, bench).read_bytes() == (
        report.write(replayed.run_dir, bench).read_bytes()
    )


def test_replay_without_a_cassette_fails(tmp_path: Path) -> None:
    with pytest.raises(CtxError, match="no cassette"):
        execute(tmp_path, plan_for(provider="replay"), None)


def test_the_provider_given_must_match_the_settings(tmp_path: Path) -> None:
    with pytest.raises(CtxError, match="does not match"):
        execute(tmp_path, plan_for(), None)


def test_a_run_id_is_not_reused_for_other_settings(tmp_path: Path) -> None:
    plan = plan_for()
    execute(tmp_path, plan, fake(plan), run_id="mine")
    other = plan_for(budgets=(0.1,))
    provider = fake(other)
    with pytest.raises(CtxError, match="other budgets"):
        execute(tmp_path, other, provider, run_id="mine")
    assert provider.requests == []
    with pytest.raises(CtxError, match="plain name"):
        execute(tmp_path, plan, fake(plan), run_id="../up")


class Spy:
    """A compressor under test: it records its inputs and returns `build(transcript, budget)`."""

    name = "spy"

    def __init__(self, build: Callable[[Transcript, Budget], str]) -> None:
        self.build = build
        self.seen: list[tuple[Transcript, Budget, tuple[str, ...]]] = []

    def compress(
        self, transcript: Transcript, budget: Budget, *, pins: Sequence[str] = ()
    ) -> base.CompressionResult:
        self.seen.append((transcript, budget, tuple(pins)))
        return base.CompressionResult(self.build(transcript, budget), 0, 0)


def register(monkeypatch: pytest.MonkeyPatch, spy: Spy) -> None:
    monkeypatch.setitem(base.REGISTRY, "spy", base.CompressorSpec(lambda resources: spy))


def test_compressors_get_no_pins_and_their_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spy = Spy(lambda transcript, budget: "short")
    register(monkeypatch, spy)
    plan = plan_for(compressors=("spy",))
    execute(tmp_path, plan, fake(plan))
    assert [pins for _, _, pins in spy.seen] == [(), (), ()]
    for transcript, budget, _ in spy.seen:
        assert budget.max_tokens == int(COUNTER.count(transcript.render()) * 0.25)


@pytest.mark.parametrize(
    ("percent", "over"), [(100, False), (105, False), (106, True), (400, True)]
)
def test_an_overrun_of_more_than_5_percent_is_cut_and_flagged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, percent: int, over: bool
) -> None:
    def build(transcript: Transcript, budget: Budget) -> str:
        return "a" * (4 * (budget.max_tokens * percent // 100))

    register(monkeypatch, Spy(build))
    plan = plan_for(compressors=("spy",))
    provider = fake(plan)
    result = execute(tmp_path, plan, provider)
    rows = [r for r in report.load_rows(result.run_dir) if r["compressor"] == "spy"]
    assert all(row["over_budget"] is over for row in rows)
    for row in rows:
        target = row["target_tokens"]
        assert row["context_tokens"] == (target if over else target * percent // 100)
    asked = [r for r in provider.requests if r.tag.endswith(":spy@0.25")]
    sizes = sorted(
        r.prompt.partition("<context>\n")[2].partition("\n")[0].count("a") for r in asked
    )
    assert sizes == sorted(4 * row["context_tokens"] for row in rows[::10])


class Summariser:
    """Stands in for a model compressor: one call per transcript, the same at every budget."""

    name = "summariser"

    def __init__(self, resources: base.Resources) -> None:
        self.resources = resources

    def compress(
        self, transcript: Transcript, budget: Budget, *, pins: Sequence[str] = ()
    ) -> base.CompressionResult:
        assert self.resources.provider is not None
        response = self.resources.provider.complete(
            ModelRequest("summarise", transcript.render(), self.resources.model, tag="sum")
        )
        return base.CompressionResult(response.text, 0, 0, usage=response.usage)


def test_compression_calls_are_planned_capped_and_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = base.CompressorSpec(Summariser, lambda transcript, counter: 1)
    monkeypatch.setitem(base.REGISTRY, "summariser", spec)
    plan = plan_for(compressors=("summariser",), budgets=(0.25, 0.1), provider="claude-code")
    assert (plan.answer_calls, plan.compression_calls, plan.expected_calls) == (12, 6, 18)

    class WithSummary(Live):
        def complete(self, request: ModelRequest) -> ModelResponse:
            if request.tag != "sum":
                return super().complete(request)
            self.requests.append(request)
            usage = Usage(calls=1, input_tokens=100, output_tokens=7)
            return ModelResponse("a summary", None, usage, request.model, self.name)

    refused = WithSummary(plan)
    with pytest.raises(CallBudgetExceeded):
        execute(tmp_path, plan, refused, max_calls=17)
    assert refused.requests == []

    provider = WithSummary(plan)
    result = execute(tmp_path, plan, provider, max_calls=18)
    # The second budget repeats the request, so its cassette answers, and the same packet
    # repeats the answer call: 3 compress + 3 (full) + 3 (none) + 3 (packet).
    assert result.calls == len(provider.requests) == 12
    rows = report.load_rows(result.run_dir)
    data = report.build(rows)
    found = {item["name"]: item for item in data["conditions"]}
    for name in ("summariser@0.25", "summariser@0.1"):
        assert found[name]["compress_usage"]["calls"] == 3
        assert found[name]["compress_usage"]["input_tokens"] == 300


def test_the_fake_provider_covers_the_model_compressors(tmp_path: Path) -> None:
    plan = plan_for(compressors=("summary", "ledger"))
    result = execute(tmp_path, plan, FakeProvider(runner.offline_model(plan)))
    assert result.calls == plan.expected_calls == 18  # 3 x (4 answers + 1 summary + 1 ledger)
    assert report.build(report.load_rows(result.run_dir))["watermark"]


def test_a_stopped_test_split_run_is_resumed_and_a_second_one_needs_a_reason(
    tmp_path: Path,
) -> None:
    bench = tmp_path / "bench"
    shutil.copytree(BENCH / "scenarios", bench / "scenarios")
    shutil.copy(BENCH / "FROZEN.json", bench)
    log = bench / report.TEST_RUNS_NAME

    offline = runner.build_plan(config(split="test"), bench, COUNTER)
    execute(tmp_path, offline, fake(offline), bench)
    plan = runner.build_plan(config(split="test", provider="claude-code"), bench, COUNTER)
    with pytest.raises(CallBudgetExceeded):
        execute(tmp_path, plan, Live(plan), bench, max_calls=1)
    assert not log.exists()

    with pytest.raises(QuotaError):
        execute(tmp_path, plan, Live(plan, stop_after=2), bench, max_calls=20)
    result = execute(tmp_path, plan, Live(plan), bench, max_calls=20)
    entries = report.read_test_runs(bench)
    assert [entry["event"] for entry in entries] == ["start", "stop", "resume", "complete"]
    assert entries[1]["cause"] == "QuotaError"
    # The refused call counts as an attempt, so 3 + 18 for a plan of 20.
    assert (entries[1]["calls"], entries[3]["calls"]) == (3, 18)
    assert {(entry["run_id"], entry["split"]) for entry in entries} == {
        (result.run_dir.name, "test")
    }
    assert "- Live test-split runs: 1 (started 2 times)" in (
        report.write(result.run_dir, bench).read_text()
    )

    # The run is over: the same command, or one with other settings, would be a second run.
    before = (result.run_dir / "rows.jsonl").read_bytes()
    other = runner.build_plan(
        config(split="test", provider="claude-code", budgets=(0.1,)), bench, COUNTER
    )
    for second in (plan, other):
        provider = Live(second)
        with pytest.raises(CtxError, match="already been run"):
            execute(tmp_path, second, provider, bench, max_calls=20)
        assert provider.requests == []
    assert report.read_test_runs(bench) == entries
    assert (result.run_dir / "rows.jsonl").read_bytes() == before

    reason = "the budget was wrong"
    execute(tmp_path, other, Live(other), bench, max_calls=20, rerun_reason=reason)
    again = report.read_test_runs(bench)[len(entries) :]
    assert [entry["event"] for entry in again] == ["start", "complete"]
    assert again[0]["reason"] == reason
    assert report.count_test_runs(bench, "test") == {"runs": 2, "starts": 3}
    assert report.count_test_runs(bench, "longmemeval") == {"runs": 0, "starts": 0}
