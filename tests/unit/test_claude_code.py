"""ClaudeCodeProvider and `doctor`, against a stub `claude` script on PATH."""

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from ctxlayer import cli
from ctxlayer.errors import CallBudgetExceeded, ProviderError, QuotaError
from ctxlayer.providers.base import ModelRequest
from ctxlayer.providers.budget import CallBudget
from ctxlayer.providers.claude_code import ClaudeCodeProvider, claude_version
from ctxlayer.providers.replay import ReplayProvider

# Each call takes the next step from plan.json (the last one repeats) and logs what it saw.
STUB = """
import json, os, sys, time

if sys.argv[1:] == ["--version"]:
    print("9.9.9 (stub)")
    sys.exit(0)
home = os.environ["STUB_DIR"]
log = os.path.join(home, "calls.jsonl")
with open(log, "a") as stream:
    stream.write(json.dumps({
        "argv": sys.argv[1:], "stdin": sys.stdin.read(), "cwd": os.getcwd(),
        "files": os.listdir("."), "env": sorted(os.environ),
    }) + "\\n")
with open(log) as stream:
    number = len(stream.readlines())
with open(os.path.join(home, "plan.json")) as stream:
    plan = json.load(stream)
step = plan[min(number, len(plan)) - 1]
time.sleep(step.get("sleep", 0))
sys.stderr.write(step.get("stderr", ""))
sys.stdout.write(step.get("stdout", ""))
sys.exit(step.get("exit", 0))
"""

SESSION_ID = "0000-session-id-must-not-be-kept"
SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
TEXT = ModelRequest("be brief", "say ok", "claude-haiku-5-5")
STRUCTURED = ModelRequest("be brief", "set ok", "claude-haiku-5-5", schema=SCHEMA)


def reply(result: str = "ok", exit_code: int = 0, **fields: Any) -> dict[str, Any]:
    payload = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": result,
        "session_id": SESSION_ID,
        "total_cost_usd": 0.001,
        "duration_api_ms": 1500,
        "usage": {
            "input_tokens": 3,
            "cache_creation_input_tokens": 100,
            "cache_read_input_tokens": 20,
            "output_tokens": 4,
        },
    }
    payload.update(fields)
    return {"stdout": json.dumps(payload), "exit": exit_code}


FAILURE = reply("API Error: 500 internal", 1, is_error=True)


class Stub:
    def __init__(self, home: Path) -> None:
        self.home = home

    def plan(self, *steps: dict[str, Any]) -> None:
        (self.home / "plan.json").write_text(json.dumps(steps))

    @property
    def calls(self) -> list[dict[str, Any]]:
        log = self.home / "calls.jsonl"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines()]


@pytest.fixture
def stub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Stub:
    binary = tmp_path / "bin" / "claude"
    binary.parent.mkdir()
    binary.write_text(f"#!{sys.executable}\n{STUB}")
    binary.chmod(0o755)
    monkeypatch.setenv("PATH", f"{binary.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STUB_DIR", str(tmp_path))
    return Stub(tmp_path)


def test_success_runs_the_planned_command(stub: Stub) -> None:
    stub.plan(reply("hello"))
    response = ClaudeCodeProvider().complete(TEXT)
    assert (response.text, response.data, response.provider) == ("hello", None, "claude-code")
    usage = response.usage
    assert (usage.calls, usage.input_tokens, usage.output_tokens) == (1, 123, 4)
    assert (usage.latency_s, usage.cost_usd_est) == (1.5, 0.001)
    (call,) = stub.calls
    assert call["argv"] == [
        "-p",
        "--restricted",
        "--strict-mcp-config",
        "--tools",
        "",
        "--disable-slash-commands",
        "--no-session-persistence",
        "--system-prompt",
        "be brief",
        "--model",
        "claude-haiku-5-5",
        "--output-format",
        "json",
    ]
    assert call["stdin"] == "say ok"
    assert call["files"] == []
    assert Path(call["cwd"]) != Path.cwd()
    assert not Path(call["cwd"]).exists()


def test_api_credentials_are_stripped(stub: Stub, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK"):
        monkeypatch.setenv(name, "secret")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "subscription")
    stub.plan(reply())
    ClaudeCodeProvider().complete(TEXT)
    env = stub.calls[0]["env"]
    assert "ANTHROPIC_API_KEY" not in env
    assert "ANTHROPIC_AUTH_TOKEN" not in env
    assert "CLAUDE_CODE_USE_BEDROCK" not in env
    assert "CLAUDE_CODE_OAUTH_TOKEN" in env
    assert os.environ["ANTHROPIC_API_KEY"] == "secret"  # only the child loses it


def test_schema_reads_structured_output(stub: Stub) -> None:
    stub.plan(reply("", structured_output={"ok": True}))
    response = ClaudeCodeProvider().complete(STRUCTURED)
    assert response.data == {"ok": True}
    assert json.loads(response.text) == {"ok": True}
    argv = stub.calls[0]["argv"]
    assert argv[-2] == "--json-schema" and json.loads(argv[-1]) == SCHEMA


def test_missing_structured_output_is_retried_then_raises(stub: Stub) -> None:
    stub.plan(reply('{"ok": true}'))
    with pytest.raises(ProviderError, match="no structured_output"):
        ClaudeCodeProvider().complete(STRUCTURED)
    assert len(stub.calls) == 2


def test_latency_falls_back_to_wall_time(stub: Stub) -> None:
    stub.plan(reply(duration_api_ms=None))
    assert ClaudeCodeProvider().complete(TEXT).usage.latency_s > 0


@pytest.mark.parametrize("exit_code", [0, 1])
def test_is_error_is_retried_once_then_raises(stub: Stub, exit_code: int) -> None:
    stub.plan(reply("API Error: 500 internal", exit_code, is_error=True))
    with pytest.raises(ProviderError, match="API Error: 500") as caught:
        ClaudeCodeProvider().complete(TEXT)
    assert not isinstance(caught.value, QuotaError)
    assert SESSION_ID not in str(caught.value)
    assert len(stub.calls) == 2


def test_one_retry_can_succeed(stub: Stub) -> None:
    stub.plan(FAILURE, reply("second"))
    response = ClaudeCodeProvider().complete(TEXT)
    assert (response.text, response.usage.calls) == ("second", 2)


def test_output_that_is_not_json(stub: Stub) -> None:
    stub.plan({"stderr": "boom", "exit": 1})
    with pytest.raises(ProviderError, match="exited 1: boom"):
        ClaudeCodeProvider().complete(TEXT)
    assert len(stub.calls) == 2


@pytest.mark.parametrize(
    "step",
    [
        reply("You've hit your limit · resets 3pm (Asia/Kolkata)", 1, is_error=True),
        reply("Claude AI usage limit reached|1798071000", 1, is_error=True),
        reply("You've hit your weekly limit", 0, is_error=True),
        reply("API Error: Request rejected", 1, is_error=True, api_error_status=429),
        {"stderr": "Error: rate limit exceeded", "exit": 1},
    ],
)
def test_quota_error_stops_at_once(stub: Stub, step: dict[str, Any]) -> None:
    stub.plan(step)
    with pytest.raises(QuotaError):
        ClaudeCodeProvider().complete(TEXT)
    assert len(stub.calls) == 1


def test_a_reply_that_mentions_limits_is_not_an_error(stub: Stub) -> None:
    stub.plan(reply("the rate limit is 429 per hour"))
    assert ClaudeCodeProvider().complete(TEXT).text.startswith("the rate limit")


def test_timeout_is_retried_once_then_raises(stub: Stub) -> None:
    stub.plan({"sleep": 60})
    with pytest.raises(ProviderError, match="timed out after 5 s"):
        ClaudeCodeProvider(timeout_s=5).complete(TEXT)
    assert len(stub.calls) == 2


def test_default_timeout() -> None:
    assert ClaudeCodeProvider().timeout_s == 180


def test_missing_cli(tmp_path: Path) -> None:
    provider = ClaudeCodeProvider(executable=str(tmp_path / "nope"))
    with pytest.raises(ProviderError, match="not found"):
        provider.complete(TEXT)
    assert claude_version(str(tmp_path / "nope")) is None


def test_retries_count_against_the_cap(stub: Stub) -> None:
    stub.plan(FAILURE, reply("second"))
    budget = CallBudget(ClaudeCodeProvider(), 2)
    budget.complete(TEXT)
    assert budget.calls == 2


def test_cap_blocks_the_retry(stub: Stub) -> None:
    stub.plan(FAILURE)
    budget = CallBudget(ClaudeCodeProvider(), 1)
    with pytest.raises(CallBudgetExceeded):
        budget.complete(TEXT)
    assert (budget.calls, len(stub.calls)) == (1, 1)


def test_cassette_holds_no_session_id(stub: Stub, tmp_path: Path) -> None:
    stub.plan(reply("kept"))
    directory = tmp_path / "cassettes"
    ReplayProvider(directory, inner=ClaudeCodeProvider()).complete(TEXT)
    (cassette,) = directory.iterdir()
    assert "kept" in cassette.read_text()
    assert SESSION_ID not in cassette.read_text()


def test_doctor_offline(stub: Stub, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "claude CLI: 9.9.9 (stub)" in out
    assert "extra eval: " in out and "extra lingua: " in out and "extra anthropic: " in out
    assert stub.calls == []


def test_doctor_live_makes_two_calls(stub: Stub, capsys: pytest.CaptureFixture[str]) -> None:
    stub.plan(reply("ok"), reply("", structured_output={"ok": True}))
    assert cli.main(["doctor", "--live", "--max-calls", "4"]) == 0
    out = capsys.readouterr().out
    assert "live: 2 calls expected, cap 4" in out
    assert "text call: ok" in out and "schema call: ok" in out
    assert "calls used: 2 of 4" in out
    assert SESSION_ID not in out
    assert len(stub.calls) == 2


@pytest.mark.parametrize(
    ("arguments", "message"),
    [([], "--live needs --max-calls"), (["--max-calls", "1"], "doctor needs 2 calls")],
)
def test_doctor_refuses_before_any_call(
    stub: Stub, capsys: pytest.CaptureFixture[str], arguments: list[str], message: str
) -> None:
    assert cli.main(["doctor", "--live", *arguments]) == 2
    assert message in capsys.readouterr().err
    assert stub.calls == []


def test_doctor_reports_quota_on_one_line(stub: Stub, capsys: pytest.CaptureFixture[str]) -> None:
    stub.plan(reply("You've hit your limit ·\nresets 3pm", 1, is_error=True))
    assert cli.main(["doctor", "--live", "--max-calls", "4"]) == 2
    captured = capsys.readouterr()
    assert captured.err.count("\n") == 1 and "resets 3pm" in captured.err
    assert "calls used: 1 of 4" in captured.out


def test_doctor_rejects_a_wrong_schema_reply(
    stub: Stub, capsys: pytest.CaptureFixture[str]
) -> None:
    stub.plan(reply("ok"), reply("", structured_output={"ok": False}))
    assert cli.main(["doctor", "--live", "--max-calls", "4"]) == 2
    assert "schema call returned" in capsys.readouterr().err
