"""`compress`, `bench run` and `bench report` from the command line, with no model.

The live path runs against a stub `claude` script on PATH. The heuristic counter stands in for
tiktoken, so these run without the `eval` extra.
"""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from ctxlayer import cli
from ctxlayer.compressors import base
from ctxlayer.providers.base import ModelRequest
from ctxlayer.providers.fake import FakeProvider
from ctxlayer.tokens import HeuristicCounter
from ctxlayer.types import Budget, Transcript

BENCH = Path(__file__).resolve().parents[2] / "bench"

# Answers every probe "not found". Fails with a 429 once STUB_LIMIT calls have been made.
STUB = """
import json, os, sys

if sys.argv[1:] == ["--version"]:
    print("9.9.9 (stub)")
    sys.exit(0)
prompt = sys.stdin.read()
log = os.environ["STUB_LOG"]
with open(log, "a") as stream:
    stream.write(json.dumps(prompt) + "\\n")
with open(log) as stream:
    number = len(stream.readlines())
if number > int(os.environ.get("STUB_LIMIT", "1000")):
    print(json.dumps({"is_error": True, "api_error_status": 429,
                      "result": "usage limit reached, resets 18:00"}))
    sys.exit(1)
ids = [json.loads(line)["id"] for line in prompt.split("per line:\\n")[1].splitlines()]
answers = [{"id": i, "found": False, "answer": ""} for i in ids]
print(json.dumps({"is_error": False, "result": "", "structured_output": {"answers": answers},
                  "usage": {"input_tokens": len(prompt) // 4, "output_tokens": 5}}))
"""


@pytest.fixture(autouse=True)
def offline_counter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "_benchmark_counter", HeuristicCounter)


@pytest.fixture
def bench(tmp_path: Path) -> Path:
    copy = tmp_path / "bench"
    shutil.copytree(BENCH / "scenarios", copy / "scenarios")
    shutil.copy(BENCH / "FROZEN.json", copy)
    return copy


@pytest.fixture
def claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put the stub first on PATH and return its call log."""
    home = tmp_path / "bin"
    home.mkdir()
    script = home / "claude"
    script.write_text(f"#!{sys.executable}\n{STUB}", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{home}{os.pathsep}{os.environ['PATH']}")
    log = tmp_path / "calls.jsonl"
    log.touch()
    monkeypatch.setenv("STUB_LOG", str(log))
    return log


def run(bench: Path, provider: str, *extra: str, split: str = "dev") -> int:
    return cli.main(
        [
            "bench",
            "run",
            "--split",
            split,
            "--compressors",
            "truncate_recent,random_turns",
            "--budgets",
            "0.25",
            "--provider",
            provider,
            "--bench-dir",
            str(bench),
            *extra,
        ]
    )


def run_dirs(bench: Path) -> list[Path]:
    return sorted((bench / "results").iterdir()) if (bench / "results").exists() else []


def test_fake_run_writes_a_watermarked_report(
    bench: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(bench, "fake", "--max-calls", "0") == 0
    out = capsys.readouterr().out
    assert "expected model calls: 12 (12 answer + 0 compression)" in out
    assert "expected live calls: 0 (provider fake)" in out
    assert "model calls made: 12" in out
    (run_dir,) = run_dirs(bench)
    text = (run_dir / "report.md").read_text()
    assert text.startswith("FAKE PROVIDER: NOT A RESULT\n")
    assert "| full | 1.00 " in text
    assert json.loads((run_dir / "report.json").read_text())["watermark"]
    assert not (bench / "cassettes").exists()

    before = (run_dir / "report.md").read_bytes()
    (run_dir / "report.md").unlink()
    assert cli.main(["bench", "report", str(run_dir), "--bench-dir", str(bench)]) == 0
    assert (run_dir / "report.md").read_bytes() == before

    capsys.readouterr()
    assert run(bench, "fake", "--max-calls", "0") == 0
    assert "model calls made: 0" in capsys.readouterr().out
    assert run_dirs(bench) == [run_dir]


@pytest.mark.parametrize(
    ("split", "budgets", "calls"),
    [("dev", "0.25", 12), ("dev", "0.25,0.10", 18), ("test", "0.25,0.10", 30)],
)
def test_dry_run_prints_the_count_and_does_nothing(
    bench: Path,
    claude: Path,
    capsys: pytest.CaptureFixture[str],
    split: str,
    budgets: str,
    calls: int,
) -> None:
    assert run(bench, "claude-code", "--dry-run", "--budgets", budgets, split=split) == 0
    out = capsys.readouterr().out
    assert f"expected model calls: {calls} " in out
    assert f"expected live calls: {calls} " in out
    assert claude.read_text() == ""
    assert run_dirs(bench) == []


def test_live_run_over_the_cap_calls_nothing(
    bench: Path, claude: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(bench, "claude-code", "--max-calls", "11") == 2
    assert "Nothing was called" in capsys.readouterr().err
    assert run(bench, "claude-code") == 2
    assert "needs --max-calls" in capsys.readouterr().err
    assert claude.read_text() == ""
    assert run_dirs(bench) == []


def test_a_quota_stop_resumes_without_duplicate_calls_and_replays(
    bench: Path,
    claude: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("STUB_LIMIT", "5")
    assert run(bench, "claude-code", "--max-calls", "12") == 2
    stopped = capsys.readouterr()
    assert "resets 18:00" in stopped.err
    assert "stopped after 6 model calls; run the same command again to resume" in stopped.out
    (run_dir,) = run_dirs(bench)
    assert cli.main(["bench", "report", str(run_dir), "--bench-dir", str(bench)]) == 2
    assert "incomplete run" in capsys.readouterr().err

    monkeypatch.delenv("STUB_LIMIT")
    assert run(bench, "claude-code", "--max-calls", "12") == 0
    assert "model calls made: 7" in capsys.readouterr().out
    prompts = claude.read_text().splitlines()
    assert len(prompts) == 13  # 12 distinct, and the one the limit refused, sent again
    assert len(set(prompts)) == 12
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert (manifest["complete"], manifest["cli_version"]) == (True, "9.9.9 (stub)")
    live = (run_dir / "report.md").read_bytes()
    assert not live.startswith(b"FAKE")

    assert run(bench, "replay") == 0
    (replayed,) = [path for path in run_dirs(bench) if path != run_dir]
    assert (replayed / "report.md").read_bytes() == live
    assert claude.read_text().splitlines() == prompts
    assert not (bench / "test_runs.jsonl").exists()


def test_compress_prints_a_packet(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    source = tmp_path / "session.jsonl"
    source.write_text(
        "".join(
            json.dumps({"role": "user", "content": f"message number {i}"}) + "\n" for i in range(50)
        )
    )
    code = cli.main(
        ["compress", str(source), "--with", "truncate_recent", "--budget", "40", "--pin", "PINNED"]
    )
    out, err = capsys.readouterr()
    assert code == 0
    assert out.startswith("PINNED\n")
    assert out.endswith("message number 49\n")
    assert HeuristicCounter().count(out.removesuffix("\n")) <= 40
    assert "in the packet" in err


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--with", "nope", "--budget", "40"], "unknown compressor"),
        (["--with", "random_turns", "--budget", "0"], "budget must be a positive"),
        (["--with", "random_turns", "--budget", "1", "--pin", "too long a pin"], "pins take"),
    ],
)
def test_compress_errors_exit_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], args: list[str], message: str
) -> None:
    source = tmp_path / "notes.txt"
    source.write_text("some notes")
    assert cli.main(["compress", str(source), *args]) == 2
    assert message in capsys.readouterr().err


class NeedsModel:
    """Stands in for a model compressor, which P05 adds."""

    name = "needs_model"

    def __init__(self, resources: base.Resources) -> None:
        self.resources = resources

    def compress(
        self, transcript: Transcript, budget: Budget, *, pins: object = ()
    ) -> base.CompressionResult:
        assert self.resources.provider is not None
        request = ModelRequest("summarise", transcript.render(), self.resources.model)
        return base.CompressionResult(self.resources.provider.complete(request).text, 0, 0)


def test_compress_with_a_model_compressor_needs_a_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    provider = FakeProvider(["the packet"])
    monkeypatch.setattr(cli, "ClaudeCodeProvider", lambda: provider)
    spec = base.CompressorSpec(NeedsModel, lambda transcript, counter: 1)
    monkeypatch.setitem(base.REGISTRY, "needs_model", spec)
    source = tmp_path / "notes.txt"
    source.write_text("a long note " * 100)
    command = ["compress", str(source), "--with", "needs_model", "--budget", "40"]

    assert cli.main(command) == 2
    assert "needs --max-calls" in capsys.readouterr().err
    assert cli.main([*command, "--max-calls", "0"]) == 2
    assert provider.requests == []
    capsys.readouterr()
    assert cli.main([*command, "--max-calls", "2"]) == 0
    assert capsys.readouterr().out == "the packet\n"
    assert len(provider.requests) == 1
