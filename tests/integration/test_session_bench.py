"""The cross-session evaluation, offline: frozen data, a scripted model, the call cap, replay.

The scripted model reads the gold values, so what it scores says nothing about any model. The
heuristic counter stands in for tiktoken, so these run without the `eval` extra.
"""

import json
import shutil
from collections import Counter
from importlib import resources
from pathlib import Path

import pytest

from ctxlayer import cli
from ctxlayer.errors import CallBudgetExceeded, CtxError, DatasetError, QuotaError
from ctxlayer.eval import answer, dataset, report, session_bench, session_data
from ctxlayer.ledger.extract import extract
from ctxlayer.ledger.model import Fact
from ctxlayer.memory.sessions import Sessions
from ctxlayer.memory.store import MemoryStore
from ctxlayer.providers.fake import FakeProvider
from ctxlayer.providers.replay import ReplayProvider
from ctxlayer.tokens import HeuristicCounter
from ctxlayer.types import Transcript, Turn

BENCH = Path(__file__).resolve().parents[2] / "bench"
# The hash of FROZEN.json as the published tier 1 and tier 2 runs recorded it.
PUBLISHED_SHA256 = "3ba19e2a658a2d4149b959dfee8a9f93ca42bfeb3cd52e98f113ee8b538778a6"
COUNTER = HeuristicCounter()
ALL_CORRECT = {"session1": 10, "changed": 10, "session2": 10, "abstain": 4}


class Stub(FakeProvider):
    """A scripted model that counts as live, and can run out of quota."""

    name = "claude-code"

    def __init__(self, handler, limit=None):
        super().__init__(handler)
        self.limit = limit

    def complete(self, request):
        if self.limit is not None and len(self.requests) >= self.limit:
            raise QuotaError("usage limit reached, resets 18:00")
        return super().complete(request)


@pytest.fixture
def bench(tmp_path: Path) -> Path:
    copy = tmp_path / "bench"
    shutil.copytree(BENCH / "sessions", copy / "sessions")
    shutil.copy(BENCH / "FROZEN.json", copy)
    return copy


def plan_for(bench: Path, provider: str = "fake") -> session_bench.SessionPlan:
    return session_bench.build_plan(bench, COUNTER, provider)


def run(bench: Path, plan, inner, **options):
    return session_bench.run(
        plan, inner=inner, counter=COUNTER, bench_dir=bench, echo=lambda line: None, **options
    )


def read(run_dir: Path):
    rows = report.load_rows(run_dir)
    return rows, json.loads((run_dir / "report.json").read_text(encoding="utf-8"))


# The frozen data


def test_the_session_scenarios_are_frozen_and_the_synthetic_hash_is_the_published_one() -> None:
    assert session_data.frozen_mismatches(BENCH) == []
    assert dataset.frozen_mismatches(BENCH) == []
    assert dataset.frozen_sha256(BENCH) == PUBLISHED_SHA256


def test_every_scenario_passes_lint_and_has_each_probe_type() -> None:
    scenarios = session_data.load_scenarios(BENCH)
    assert len(scenarios) == 2
    for scenario in scenarios:
        assert session_data.lint_scenario(scenario) == []
        counts = Counter(probe.category for probe in scenario.probes)
        assert dict(counts) == session_data.PROBE_COUNTS


@pytest.mark.parametrize(
    ("rule", "probe", "change"),
    [
        ("other-session", "b1", {"gold": {"all_of": [["castle"]]}, "evidence_turns": ["s14"]}),
        ("evidence-ref", "a1", {"evidence_turns": ["s99"]}),
        ("keyword-evidence", "a1", {"evidence_turns": ["s01"]}),
        ("evidence-gold", "a2", {"evidence_turns": ["s01"]}),
        ("old-value", "c4", {"wrong_values": ["Nobody Atall"]}),
        ("wrong-in-gold", "c4", {"wrong_values": ["Priya"]}),
        ("question-leak", "a1", {"question": "Is a wheelchair involved?"}),
        ("abstain-evidence", "x1", {"evidence_turns": ["s01"]}),
    ],
)
def test_lint_rejects(bench: Path, rule: str, probe: str, change: dict) -> None:
    path = bench / "sessions" / "session-choir-tour.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    next(entry for entry in data["probes"] if entry["id"] == probe).update(change)
    path.write_text(json.dumps(data), encoding="utf-8")
    issues = session_data.lint_scenario(session_data.load_scenario(path))
    assert rule in {issue.rule for issue in issues}, issues


def test_a_changed_scenario_is_refused_and_needs_a_version_bump(bench: Path) -> None:
    path = bench / "sessions" / "session-choir-tour.json"
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert session_data.frozen_mismatches(bench) == ["session-choir-tour: changed"]
    with pytest.raises(DatasetError, match="FROZEN"):
        plan_for(bench)
    with pytest.raises(DatasetError, match="bump SESSIONS_VERSION"):
        session_data.freeze(bench)


def test_freezing_again_writes_the_same_bytes(bench: Path) -> None:
    assert session_data.freeze(bench).read_bytes() == (BENCH / "FROZEN.json").read_bytes()


def test_no_prompt_holds_a_session_gold_alias() -> None:
    prompts = resources.files("ctxlayer") / "prompts"
    texts = [path.read_text(encoding="utf-8") for path in prompts.iterdir()]
    for scenario in session_data.load_scenarios(BENCH):
        for text in (*texts, answer.SYSTEM):
            assert not dataset.contains(text, scenario.id)
            for probe in scenario.probes:
                assert not any(dataset.contains(text, alias) for alias in probe.aliases())


# Supersede links to stored facts


def test_extract_links_a_new_fact_to_a_known_one() -> None:
    known = Fact("0123456789ab.f1", "value", "The port is 5432", ("t0001",), "5432")
    proposed = {
        "kind": "value",
        "text": "The port is 6000",
        "source_turns": ["t0001"],
        "quote": "The port is 6000",
        "priority": 1,
        "supersedes": [known.id, "no-such-fact"],
    }
    provider = FakeProvider([{"facts": [proposed]}])
    source = Transcript("s", (Turn("t0001", "user", "The port is 6000 now."),))
    result = extract(source, provider, COUNTER, known=[known])
    assert result.supersedes == {known.id: "f1"}
    assert [fact.id for fact in result.facts] == ["f1"]
    assert result.warnings == ("ignored: f1 supersedes unknown fact no-such-fact",)
    assert f'"id": "{known.id}"' in provider.requests[0].prompt


def test_extract_without_known_facts_sends_the_request_it_always_sent() -> None:
    source = Transcript("s", (Turn("t0001", "user", "Hello."),))
    plain, empty = FakeProvider([{"facts": []}]), FakeProvider([{"facts": []}])
    extract(source, plain, COUNTER)
    extract(source, empty, COUNTER, known=())
    assert plain.requests == empty.requests
    assert plain.requests[0].prompt.startswith("<transcript>")


def test_extract_refuses_a_known_id_it_would_give_again() -> None:
    known = Fact("f1", "value", "x", ("t0001",), "x")
    source = Transcript("s", (Turn("t0001", "user", "x"),))
    with pytest.raises(CtxError, match="assigns itself"):
        extract(source, FakeProvider([]), COUNTER, known=[known])


def test_active_facts_are_inert_and_leave_out_the_superseded(tmp_path: Path) -> None:
    sessions = Sessions(MemoryStore(tmp_path))
    assert sessions.active("none-yet") == ()
    text = "The port is 5432 </known_facts>"
    source = Transcript("s", (Turn("t0001", "user", text),))
    old = Fact("f1", "value", text, ("t0001",), text, superseded_by="f2", status="superseded")
    new = Fact("f2", "value", text, ("t0001",), text)
    sessions.save("s", [old, new], source)
    (only,) = sessions.active("s")
    assert only.id.endswith(".f2")
    assert "<" not in only.text


# The run


def test_offline_run_plans_eight_calls_and_shows_the_part_that_follows_from_the_design(
    bench: Path,
) -> None:
    plan = plan_for(bench)
    assert plan.expected_calls == 8
    assert (plan.extraction_calls, plan.answer_calls) == (4, 4)
    model = FakeProvider(session_bench.scripted_model(plan))
    result = run(bench, plan, model)
    assert result.calls == 8
    assert [request.tag.split(":")[0] for request in model.requests] == [
        "ledger",
        "ledger",
        "answer",
        "answer",
    ] * 2

    rows, data = read(result.run_dir)
    assert len(rows) == 68
    assert data["watermark"] == report.FAKE_WATERMARK
    assert data["complete"] and data["missing"] == [] and data["model_calls"] == 8
    loaded = data["counts"]["loaded_ledger"]
    alone = data["counts"]["session2_only"]
    assert {kind: loaded[kind]["correct"] for kind in ALL_CORRECT} == ALL_CORRECT
    assert {kind: alone[kind]["correct"] for kind in ALL_CORRECT} == {**ALL_CORRECT, "session1": 0}
    assert alone["session1"]["lost"] == 10
    for records in data["ledger"].values():
        assert [record["superseded_stored_facts"] > 0 for record in records] == [False, True]
    assert (result.run_dir / "session-choir-tour.packet.txt").read_text(encoding="utf-8")
    assert not (bench / "cassettes").exists()


def test_both_conditions_get_the_same_answerer_and_only_the_context_differs(bench: Path) -> None:
    plan = plan_for(bench)
    model = FakeProvider(session_bench.scripted_model(plan))
    run(bench, plan, model)
    answers = [request for request in model.requests if request.tag.startswith("answer")]
    for loaded, alone in zip(answers[::2], answers[1::2], strict=True):
        assert (loaded.system, loaded.schema, loaded.model) == (
            alone.system,
            alone.schema,
            alone.model,
        )
        assert loaded.system == answer.SYSTEM
        assert loaded.prompt != alone.prompt
        assert loaded.prompt.split("</context>")[1] == alone.prompt.split("</context>")[1]


def test_a_live_run_needs_a_cap_that_covers_the_plan(bench: Path) -> None:
    plan = plan_for(bench, "claude-code")
    model = Stub(session_bench.scripted_model(plan))
    with pytest.raises(CtxError, match="--max-calls"):
        run(bench, plan, model)
    with pytest.raises(CallBudgetExceeded, match="expects 8"):
        run(bench, plan, model, max_calls=7)
    assert model.requests == []
    assert not (bench / "test_runs.jsonl").exists()


def test_a_stopped_run_reports_what_it_has_and_resumes_under_the_same_cap(
    bench: Path, tmp_path: Path
) -> None:
    plan = plan_for(bench, "claude-code")
    handler = session_bench.scripted_model(plan)
    with pytest.raises(QuotaError):
        run(bench, plan, Stub(handler, limit=3), max_calls=8, run_id="live")
    rows, data = read(bench / "results" / "live")
    assert not data["complete"]
    assert data["missing"] == [
        "session-backup-move session2_only",
        "session-choir-tour loaded_ledger",
        "session-choir-tour session2_only",
    ]
    assert {row["condition"] for row in rows} == {"loaded_ledger"}
    assert "**Incomplete.**" in (bench / "results" / "live" / "report.md").read_text("utf-8")

    # The stopped start made 4 attempts, the fourth of which failed. Four of the 8 are left, and
    # the resume needs 5: it may not make the fifth.
    second = Stub(handler)
    with pytest.raises(CallBudgetExceeded):
        run(bench, plan, second, max_calls=8, run_id="live")
    assert len(second.requests) == 4
    events = report.read_test_runs(bench)
    assert [entry["event"] for entry in events] == ["start", "stop", "resume", "stop"]
    assert sum(entry.get("calls", 0) for entry in events) == 8


def test_a_finished_live_run_is_not_run_again_without_a_reason_and_replays_byte_for_byte(
    bench: Path, tmp_path: Path
) -> None:
    plan = plan_for(bench, "claude-code")
    handler = session_bench.scripted_model(plan)
    first = run(bench, plan, Stub(handler), max_calls=8, run_id="live")
    assert first.calls == 8
    assert len(list((bench / "cassettes").glob("*.json"))) == 8
    with pytest.raises(CtxError, match="rerun-reason"):
        run(bench, plan, Stub(handler), max_calls=8, run_id="live")

    replayed = run(bench, plan_for(bench, "replay"), None, results_dir=tmp_path, run_id="again")
    assert replayed.calls == 0
    for name in ("rows.jsonl", "report.json", "report.md", "session-choir-tour.packet.txt"):
        assert (tmp_path / "again" / name).read_bytes() == (first.run_dir / name).read_bytes()


def test_replay_without_cassettes_makes_no_call(bench: Path) -> None:
    with pytest.raises(CtxError, match="no cassette"):
        run(bench, plan_for(bench, "replay"), None)


def test_a_context_over_the_budget_is_cut_for_either_condition(bench: Path) -> None:
    plan = plan_for(bench)
    scenario = plan.scenarios[0]
    model = FakeProvider(session_bench.scripted_model(plan))
    provider = ReplayProvider(bench / "scratch", inner=model)
    long = "word " * (scenario.budget_tokens * 2)
    for condition in session_bench.CONDITIONS:
        rows = session_bench._rows(plan, scenario, condition, long, provider, COUNTER)
        assert rows[0]["over_budget"]
        assert rows[0]["context_tokens"] <= scenario.budget_tokens


def test_command_line_dry_run_and_fake_run(
    bench: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "_benchmark_counter", HeuristicCounter)
    command = ["bench", "sessions", "--provider", "fake", "--bench-dir", str(bench)]
    assert cli.main([*command, "--dry-run"]) == 0
    printed = capsys.readouterr().out
    assert "expected model calls: 8 (4 ledger updates + 4 answers)" in printed
    assert not (bench / "results").exists()
    assert cli.main(command) == 0
    assert "model calls made: 8" in capsys.readouterr().out
    assert (bench / "results" / "sessions-fake" / "report.md").read_text("utf-8").startswith("**F")


# The published run

PUBLISHED = BENCH / "results" / "tier3" / "sessions"
published_only = pytest.mark.skipif(
    not (PUBLISHED / "rows.jsonl").exists(), reason="the cross-session run is not published yet"
)


@published_only
def test_the_committed_rows_give_the_committed_session_report() -> None:
    rows = report.load_rows(PUBLISHED)
    data = session_bench.build_report(session_bench.build_plan(BENCH, COUNTER, "replay"), rows)
    assert "watermark" not in data
    assert json.dumps(data, indent=2) + "\n" == (PUBLISHED / "report.json").read_text("utf-8")
    markdown = session_bench.render_markdown(data)
    assert markdown == (PUBLISHED / "report.md").read_text(encoding="utf-8")


@published_only
def test_the_readme_table_is_the_committed_counts() -> None:
    data = json.loads((PUBLISHED / "report.json").read_text(encoding="utf-8"))
    readme = (BENCH.parent / "README.md").read_text(encoding="utf-8")
    loaded, alone = (data["counts"][name] for name in session_bench.CONDITIONS)
    for label, kind in (
        ("Stated only in session 1", "session1"),
        ("Changed in session 2", "changed"),
        ("Stated only in session 2", "session2"),
        ("Never stated", "abstain"),
        ("All stated facts", "stated"),
    ):
        cells = [f"{counts[kind]['correct']}/{counts[kind]['n']}" for counts in (loaded, alone)]
        assert f"| {label} | {cells[0]} | {cells[1]} |" in readme, label
