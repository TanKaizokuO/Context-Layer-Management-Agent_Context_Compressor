import argparse
import dataclasses
import json
from pathlib import Path

import pytest

from ctxlayer import cli
from ctxlayer.errors import (
    BudgetError,
    CallBudgetExceeded,
    CtxError,
    PathError,
    ProviderError,
    QuotaError,
    TranscriptError,
)
from ctxlayer.types import Budget, Transcript, Turn, Usage


def write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def line(**fields: object) -> str:
    return json.dumps(fields)


def test_turn_round_trip() -> None:
    turn = Turn("t0001", "tool", "out", name="bash", ts="2026-12-24T00:00:00Z")
    assert Turn.from_dict(turn.to_dict()) == turn


def test_transcript_budget_usage_round_trip() -> None:
    transcript = Transcript("s", (Turn("a", "user", "hi"), Turn("b", "assistant", "yo")))
    assert Transcript.from_dict(json.loads(json.dumps(transcript.to_dict()))) == transcript
    assert Budget.from_dict(Budget(10).to_dict()) == Budget(10)
    usage = Usage(1, 2, 3, 0.5, 0.01)
    assert Usage.from_dict(usage.to_dict()) == usage


def test_types_are_frozen() -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        Turn("a", "user", "hi").content = "no"  # type: ignore[misc]


def test_usage_adds() -> None:
    total = sum([Usage(1, 10, 2, 1.0, 0.1), Usage(1, 5, 1, 0.5, 0.2)], Usage())
    assert (total.calls, total.input_tokens, total.output_tokens) == (2, 15, 3)
    assert total.latency_s == pytest.approx(1.5)
    assert total.cost_usd_est == pytest.approx(0.3)


def test_render() -> None:
    transcript = Transcript("s", (Turn("t0001", "user", "a"), Turn("t0002", "tool", "b\nc")))
    assert transcript.render() == "[t0001 user] a\n[t0002 tool] b\nc"


def test_load_jsonl_with_default_ids(tmp_path: Path) -> None:
    text = "\n".join(
        [line(role="user", content="a"), "", line(id="x", role="tool", content="b\u2028c")]
        + [line(role="assistant", content="d", extra=1)]
    )
    path = write(tmp_path, "run.jsonl", text + "\n")
    transcript = Transcript.load(path)
    assert transcript.id == "run"
    assert [turn.id for turn in transcript.turns] == ["t0001", "x", "t0003"]
    assert transcript.turns[1].content == "b\u2028c"


def test_load_unescaped_line_separator(tmp_path: Path) -> None:
    text = json.dumps({"role": "user", "content": "a\u2028b"}, ensure_ascii=False)
    transcript = Transcript.load(write(tmp_path, "u.jsonl", text))
    assert transcript.turns[0].content == "a\u2028b"


def test_load_plain_text_is_one_user_turn(tmp_path: Path) -> None:
    path = write(tmp_path, "notes.txt", "{not json\nsecond line\n")
    transcript = Transcript.load(path)
    assert transcript.turns == (Turn("t0001", "user", "{not json\nsecond line\n"),)


@pytest.mark.parametrize("name", ["empty.txt", "empty.jsonl"])
def test_load_empty_file(tmp_path: Path, name: str) -> None:
    assert Transcript.load(write(tmp_path, name, "  \n")).turns == ()


@pytest.mark.parametrize(
    ("second_line", "message"),
    [
        ("{bad", "line 2: bad JSON"),
        ("[1]", "line 2: turn must be a JSON object"),
        ('{"role": "user"}', "line 2: turn is missing content"),
        ('{"role": "robot", "content": "x"}', "line 2: turn role"),
        ('{"role": "user", "content": 4}', "line 2: turn content"),
        ('{"id": "", "role": "user", "content": "x"}', "line 2: turn id"),
        ('{"id": "t0001", "role": "user", "content": "x"}', "line 2: duplicate turn id: t0001"),
    ],
)
def test_load_jsonl_errors(tmp_path: Path, second_line: str, message: str) -> None:
    path = write(tmp_path, "bad.jsonl", line(role="user", content="ok") + "\n" + second_line)
    with pytest.raises(TranscriptError, match=message):
        Transcript.load(path)


def test_load_missing_or_binary_file(tmp_path: Path) -> None:
    with pytest.raises(TranscriptError, match="cannot read"):
        Transcript.load(tmp_path / "nope.jsonl")
    binary = tmp_path / "bin.txt"
    binary.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(TranscriptError, match="cannot read"):
        Transcript.load(binary)


def test_duplicate_ids_raise() -> None:
    with pytest.raises(TranscriptError, match="duplicate turn id"):
        Transcript("s", (Turn("a", "user", "1"), Turn("a", "user", "2")))


@pytest.mark.parametrize("value", [0, -1, 1.5])
def test_budget_rejects_bad_values(value: int) -> None:
    with pytest.raises(BudgetError):
        Budget(value)


def test_error_hierarchy() -> None:
    for error in (TranscriptError, BudgetError, ProviderError, CallBudgetExceeded, PathError):
        assert issubclass(error, CtxError)
    assert issubclass(QuotaError, ProviderError)


def test_cli_maps_ctx_error_to_exit_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(_: argparse.Namespace) -> int:
        raise TranscriptError("first\nsecond")

    parser = argparse.ArgumentParser()
    parser.set_defaults(handler=fail)
    monkeypatch.setattr(cli, "build_parser", lambda: parser)
    assert cli.main([]) == 2
    assert capsys.readouterr().err == "ctxlayer: first second\n"
