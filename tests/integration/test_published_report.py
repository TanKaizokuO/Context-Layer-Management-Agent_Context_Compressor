"""The LongMemEval path from the command line to the published files, and the published numbers.

The end-to-end tests use the invented questions of `tests/fixtures/longmemeval_mini.json` and make
no model call. The tests of `bench/results/tier1/` are skipped until it exists.
"""

import json
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from ctxlayer import cli
from ctxlayer.errors import QuotaError
from ctxlayer.eval import judge, longmemeval, report, runner
from ctxlayer.providers.base import ModelRequest, ModelResponse
from ctxlayer.providers.fake import FakeProvider
from ctxlayer.tokens import HeuristicCounter

ROOT = Path(__file__).resolve().parents[2]
TIER1 = ROOT / "bench/results/tier1"
TIER2 = ROOT / "bench/results/tier2"
FIXTURE = ROOT / "tests/fixtures/longmemeval_mini.json"
COMPRESSORS = ("truncate_recent", "summary", "ledger")
CALLS = 87  # 12 questions x 5 answers, 12 x 2 compressions, 60 answers / 20 per judge call


# LongMemEval, end to end


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A bench directory with the fixture's ids and a judge that passed calibration."""
    home = tmp_path / "bench"
    home.mkdir()
    cache = tmp_path / "cache"
    cache.mkdir()
    shutil.copy(FIXTURE, cache / longmemeval.FILENAME)
    monkeypatch.setattr(longmemeval, "SHA256", longmemeval._file_sha256(FIXTURE))
    longmemeval.sync_ids(home / longmemeval.IDS_NAME, longmemeval.load_records(FIXTURE))

    path = home / judge.CALIBRATION_NAME
    shutil.copy(ROOT / "bench" / judge.CALIBRATION_NAME, path)
    calibration = judge.load_calibration(path)
    known = {(p.question, p.candidate): calibration.labels[p.id] for p in calibration.pairs}

    def label(request: ModelRequest) -> dict[str, Any]:
        body = request.prompt.partition("<pairs>\n")[2].partition("\n</pairs>")[0]
        pairs = [json.loads(line) for line in body.splitlines()]
        return {
            "labels": [
                {"id": pair["id"], "label": known[pair["question"], pair["candidate"]]}
                for pair in pairs
            ]
        }

    judge.calibrate(FakeProvider(label), calibration)
    monkeypatch.setattr(cli, "_benchmark_counter", HeuristicCounter)
    monkeypatch.setattr(cli, "claude_version", lambda: "9.9.9 (stub)")
    return home


def run(bench: Path, provider: str, *extra: str) -> int:
    return cli.main(
        [
            *("bench", "run", "--split", "longmemeval", "--budgets", "0.25"),
            *("--compressors", ",".join(COMPRESSORS), "--provider", provider),
            *("--bench-dir", str(bench), "--cache-dir", str(bench.parent / "cache")),
            *extra,
        ]
    )


class Live:
    """Passes for the live provider, but the offline model answers.

    Every answer under `summary` is wrong, so that all three judge labels occur.
    """

    name = "claude-code"

    def __init__(self, bench: Path) -> None:
        config = runner.RunConfig("longmemeval", COMPRESSORS, (0.25,), "claude-code")
        plan = runner.build_plan(config, bench, HeuristicCounter(), bench.parent / "cache")
        self.model = FakeProvider(runner.offline_model(plan))
        self.stop_after: int | None = None

    @property
    def requests(self) -> list[ModelRequest]:
        return self.model.requests

    def complete(self, request: ModelRequest) -> ModelResponse:
        if self.stop_after is not None and len(self.requests) >= self.stop_after:
            raise QuotaError("usage limit reached, resets at 18:00")
        response = replace(self.model.complete(request), provider=self.name)
        if request.tag.endswith(":summary@0.25"):
            data = {"answers": [{"id": "q1", "found": True, "answer": "a guess"}]}
            response = replace(response, text=json.dumps(data), data=data)
        return response


@pytest.fixture
def live(bench: Path, monkeypatch: pytest.MonkeyPatch) -> Live:
    provider = Live(bench)
    monkeypatch.setattr(cli, "ClaudeCodeProvider", lambda: provider)
    return provider


def only_run(bench: Path) -> Path:
    (found,) = (path for path in (bench / "results").iterdir() if path.name != "tier1")
    return found


def test_the_fake_provider_runs_longmemeval_through_the_judge(
    bench: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(bench, "fake", "--max-calls", "0") == 0
    assert f"model calls made: {CALLS}" in capsys.readouterr().out
    run_dir = only_run(bench)
    data = json.loads((run_dir / "report.json").read_text())
    assert data["watermark"] == report.FAKE_WATERMARK
    labels = data["judge"]["labels"]
    # The fixture states 8 of the 12 golds word for word, which is all the offline model finds.
    assert labels["full"] == {"correct": 8, "stale_or_wrong": 0, "declined": 4}
    assert labels["none"] == {"correct": 0, "stale_or_wrong": 0, "declined": 12}
    assert not (bench / "cassettes-longmemeval").exists()
    assert cli.main(["bench", "report", str(run_dir), "--bench-dir", str(bench), "--publish"]) == 2
    assert "fake replies" in capsys.readouterr().err
    assert not (bench / "results/tier1").exists()


def test_dry_run_and_the_cap_count_the_judge(
    bench: Path, live: Live, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(bench, "claude-code", "--dry-run") == 0
    expected = f"expected model calls: {CALLS} (60 answer + 24 compression + 3 judge)"
    assert expected in capsys.readouterr().out
    assert run(bench, "claude-code", "--max-calls", str(CALLS - 1)) == 2
    assert "Nothing was called" in capsys.readouterr().err
    assert live.requests == []
    assert not (bench / "results").exists()


@pytest.mark.parametrize("stop_after", [5, 84, 86])  # while answering, before and in the judge
def test_an_interrupted_run_resumes_and_publishes_no_dataset_text(
    bench: Path, live: Live, capsys: pytest.CaptureFixture[str], stop_after: int
) -> None:
    live.stop_after = stop_after
    assert run(bench, "claude-code", "--max-calls", str(CALLS)) == 2
    assert "resets at 18:00" in capsys.readouterr().err
    run_dir = only_run(bench)
    publish = ["bench", "report", str(run_dir), "--bench-dir", str(bench), "--publish"]
    assert cli.main(publish) == 2

    live.stop_after = None
    assert run(bench, "claude-code", "--max-calls", str(CALLS)) == 0
    assert f"model calls made: {CALLS - stop_after}" in capsys.readouterr().out
    prompts = [(request.system, request.prompt) for request in live.requests]
    assert len(prompts) == len(set(prompts)) == CALLS
    events = [entry["event"] for entry in report.read_test_runs(bench)]
    assert events == ["start", "stop", "resume", "complete"]

    judged = [request for request in live.requests if request.tag.startswith("judge:")]
    assert [request.prompt.count('"candidate"') for request in judged] == [20, 20, 20]
    for request in judged:
        assert not any(name in request.system + request.prompt for name in (*COMPRESSORS, "0.25"))

    assert cli.main(publish) == 0
    published = bench / "results/tier1/longmemeval"
    data = json.loads((published / "report.json").read_text())
    assert data["judge"]["labels"]["summary@0.25"] == {
        "correct": 0,
        "stale_or_wrong": 12,
        "declined": 0,
    }
    found = {item["name"]: item for item in data["conditions"]}
    assert (data["eligible"], found["summary@0.25"]["corruption"]) == (8, 1.0)
    assert set(data["recall_by_category"]["full"]) == set(longmemeval.TYPES)
    assert data["test_runs"] == {"runs": 1, "starts": 2}

    files = [*published.iterdir(), bench / report.TEST_RUNS_NAME]
    assert {path.name for path in files} == {
        *("manifest.json", "rows.jsonl", "report.json", "report.md", "test_runs.jsonl")
    }
    text = "\n".join(path.read_text(encoding="utf-8") for path in files)
    for record in longmemeval.load_records(FIXTURE):
        assert record["question"] not in text
        for session in record["haystack_sessions"]:
            for message in session:
                assert message["content"] not in text

    # The replies went to the ignored directory, and they alone rebuild the report.
    assert not (bench / "cassettes").exists()
    assert len(list((bench / "cassettes-longmemeval").glob("*.json"))) == CALLS
    assert run(bench, "replay", "--run-id", "again") == 0
    assert (bench / "results/again/report.md").read_bytes() == (
        (published / "report.md").read_bytes()
    )
    assert len(live.requests) == CALLS


def test_longmemeval_replies_never_go_where_git_would_take_them(
    bench: Path, live: Live, capsys: pytest.CaptureFixture[str]
) -> None:
    target = str(bench / "cassettes")
    assert run(bench, "claude-code", "--max-calls", "90", "--cassettes", target) == 2
    assert "must not go into" in capsys.readouterr().err
    assert live.requests == []
    if not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    reply = f"bench/{runner.LONGMEMEVAL_CASSETTES}/reply.json"
    done = subprocess.run(["git", "check-ignore", "--quiet", reply], cwd=ROOT, check=False)
    assert done.returncode == 0


def _uncalibrated(bench: Path) -> None:
    path = bench / judge.CALIBRATION_NAME
    data = json.loads(path.read_text(encoding="utf-8"))
    data["result"]["matched"] = 35
    path.write_text(json.dumps(data), encoding="utf-8")


def _damaged(bench: Path) -> None:
    (bench.parent / "cache" / longmemeval.FILENAME).write_text("[]", encoding="utf-8")


@pytest.mark.parametrize(
    ("spoil", "message"), [(_uncalibrated, "not scored"), (_damaged, "bench fetch")]
)
def test_nothing_is_called_when_the_answers_could_not_be_scored(
    bench: Path,
    live: Live,
    capsys: pytest.CaptureFixture[str],
    spoil: Callable[[Path], None],
    message: str,
) -> None:
    spoil(bench)
    assert run(bench, "claude-code", "--max-calls", "90") == 2
    assert message in capsys.readouterr().err
    assert live.requests == []


# The published run

published_only = pytest.mark.skipif(not TIER1.exists(), reason="tier 1 is not published yet")
SECTIONS = {"synthetic": "Synthetic transcripts", "longmemeval": "LongMemEval subset"}


def readme_rows(heading: str) -> dict[str, list[str]]:
    """The cells of the table under `heading`, by the name in its first column."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    section = text.partition(f"### {heading}\n")[2].partition("\n#")[0]
    lines = [line for line in section.splitlines() if line.startswith("|")]
    table = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]
    return {cells[0]: cells[1:] for cells in table[2:]}


def expected_numbers(item: dict[str, Any]) -> list[list[str]]:
    """The numbers each cell of a README row must hold, in order."""

    def plain(*values: float | None) -> list[str]:
        return [f"{value:.2f}" for value in values if value is not None]

    difference = item["difference_from_truncate_recent"]
    if difference is None or difference["estimate"] is None:
        signed = []
    else:
        signed = [f"{difference[key]:+.2f}" for key in ("estimate", "low", "high")]
    return [
        plain(item["recall"], *(item["recall_interval"] or ())),
        signed,
        plain(item["corruption"]),
        plain(item["false_memory"]),
        plain(item["raw_accuracy"]),
        plain(item["size_of_source"]),
        [str(item["over_budget"])],
    ]


@published_only
@pytest.mark.parametrize("name", SECTIONS)
def test_the_readme_table_matches_the_committed_json(name: str) -> None:
    data = json.loads((TIER1 / name / "report.json").read_text(encoding="utf-8"))
    rows = readme_rows(SECTIONS[name])
    assert list(rows) == [item["name"] for item in data["conditions"]]
    for item in data["conditions"]:
        cells = rows[item["name"]]
        numbers = [re.findall(r"[+-]?\d+(?:\.\d+)?", cell) for cell in cells]
        assert numbers == expected_numbers(item), item["name"]
        difference = item["difference_from_truncate_recent"]
        unclear = (
            bool(difference and difference["estimate"] is not None)
            and not (difference["measurable"])
        )
        assert ("no measurable difference" in cells[1]) is unclear, item["name"]


@published_only
@pytest.mark.parametrize("name", SECTIONS)
def test_the_committed_rows_give_the_committed_report(name: str) -> None:
    rows = report.load_rows(TIER1 / name)
    runs = report.count_test_runs(ROOT / "bench", rows[0]["split"])
    data = report.build(rows, test_runs=runs)
    assert "watermark" not in data
    committed = (TIER1 / name / "report.json").read_text(encoding="utf-8")
    assert json.dumps(data, indent=2) + "\n" == committed
    assert report.markdown(data) == (TIER1 / name / "report.md").read_text(encoding="utf-8")


tier2_published = all((TIER2 / name / "rows.jsonl").exists() for name in SECTIONS)


@published_only
@pytest.mark.parametrize("path", ["README.md", "docs/benchmark.md"])
def test_no_result_is_left_to_fill_in(path: str) -> None:
    text = (ROOT / path).read_text(encoding="utf-8")
    left = re.findall(r"<!-- result: (\S+) -->", text)
    assert [name for name in left if tier2_published or not name.startswith("tier2-")] == []


@pytest.mark.skipif(not tier2_published, reason="tier 2 is not published yet")
def test_the_committed_trade_off_is_current_and_in_the_docs() -> None:
    data = report.tradeoff(ROOT / "bench")
    committed = (TIER2 / "tradeoff.json").read_text(encoding="utf-8")
    assert json.dumps(data, indent=2) + "\n" == committed
    assert report.tradeoff_markdown(data) == (TIER2 / "tradeoff.md").read_text(encoding="utf-8")
    for path in ("README.md", "docs/benchmark.md"):
        text = (ROOT / path).read_text(encoding="utf-8")
        for split in data["splits"].values():
            assert "\n".join(report.tradeoff_table(split["conditions"])) in text, path
