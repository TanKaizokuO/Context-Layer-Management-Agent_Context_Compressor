"""The installed skill: `ctx.py` run by path, with nothing but the standard library."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ctxlayer import cli
from ctxlayer.tokens import HeuristicCounter

SKILL = Path(__file__).resolve().parents[2] / "skills" / "compress-context"
PIN = "Goal: ship the export."
TURNS = (
    "Never write to the prod database.",
    "The timeout is 30 s.",
    "Raise it: the timeout is 60 s.",
)


def _fact(id: str, kind: str, text: str, turn: int, **changes: object) -> dict[str, object]:
    return {
        "id": id,
        "kind": kind,
        "text": text,
        "source_turns": [f"t{turn:04d}"],
        "quote": TURNS[turn - 1],
        **changes,
    }


FACTS = [
    _fact("f1", "constraint", "Never write to the prod database", 1, priority=1),
    _fact("f2", "value", "The timeout is 30 s", 2, superseded_by="f3"),
    _fact("f3", "value", "The timeout is 60 s", 3, priority=1),
    _fact("f4", "value", "The timeout is 90 s", 2),
    *(
        _fact(f"b{n}", "other", f"Background note {'x' * (80 + n)}", 1, priority=3)
        for n in range(5)
    ),
]


@pytest.fixture
def skill(tmp_path: Path) -> Path:
    target = tmp_path / "agent home with spaces" / "compress-context"
    shutil.copytree(SKILL, target, ignore=shutil.ignore_patterns("__pycache__"))
    return target


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "another project with spaces"
    folder.mkdir()
    turns = "".join(json.dumps({"role": "user", "content": text}) + "\n" for text in TURNS)
    (folder / "source.jsonl").write_text(turns, encoding="utf-8")
    (folder / "facts.json").write_text(json.dumps({"facts": FACTS}), encoding="utf-8")
    return folder


def _run(skill: Path, project: Path, *args: str) -> subprocess.CompletedProcess[str]:
    # -I ignores PYTHONPATH and the user site; -S leaves out site-packages, installed ctxlayer
    # included. Only the standard library and the bundled copy can be imported.
    return subprocess.run(
        [sys.executable, "-I", "-S", str(skill / "scripts" / "ctx.py"), *args],
        cwd=project,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )


def _pack_args(budget: int, source: str = "source.jsonl") -> list[str]:
    return ["pack", "--facts", "facts.json", "--source", source, "--budget", str(budget)]


def test_packs_only_facts_that_the_source_supports(skill: Path, project: Path) -> None:
    result = _run(skill, project, *_pack_args(2000))

    assert result.returncode == 0, result.stderr
    assert "- [constraint] Never write to the prod database (t0001)" in result.stdout
    assert "The timeout is 60 s" in result.stdout
    assert "30 s" not in result.stdout
    assert "90 s" not in result.stdout
    assert "dropped f2 (superseded)" in result.stderr
    assert "dropped f4 (unverified_number)" in result.stderr


def test_budget_holds_with_a_pin(skill: Path, project: Path) -> None:
    result = _run(skill, project, *_pack_args(40), "--pin", PIN)

    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(PIN + "\n")
    assert HeuristicCounter().count(result.stdout.removesuffix("\n")) <= 40
    assert "Never write to the prod database" in result.stdout
    assert "(budget)" in result.stderr


def test_gives_the_same_output_as_the_ctxlayer_command(
    skill: Path,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    args = [*_pack_args(40), "--pin", PIN]
    script = _run(skill, project, *args)
    monkeypatch.chdir(project)

    code = cli.main(args)

    captured = capsys.readouterr()
    assert (script.returncode, script.stdout, script.stderr) == (code, captured.out, captured.err)


@pytest.mark.parametrize(
    ("args", "content"),
    [
        pytest.param(
            ["pack", "--facts", "facts.json", "--budget", "500"], None, id="no-source-argument"
        ),
        pytest.param(_pack_args(500, "missing.jsonl"), None, id="missing-source"),
        pytest.param(_pack_args(500, "bad.txt"), " \n", id="empty-source"),
        pytest.param(
            _pack_args(500, "bad.jsonl"), '{"type": "user", "message": {}}\n', id="not-turns"
        ),
    ],
)
def test_refuses_to_pack_without_a_readable_source(
    skill: Path, project: Path, args: list[str], content: str | None
) -> None:
    if content is not None:
        (project / args[args.index("--source") + 1]).write_text(content, encoding="utf-8")

    result = _run(skill, project, *args)

    assert result.returncode == 2
    assert result.stdout == ""
    assert "Traceback" not in result.stderr


def test_the_documented_example_gives_the_documented_packet(skill: Path, project: Path) -> None:
    document = (skill / "references" / "ledger-format.md").read_text(encoding="utf-8")
    blocks = dict(re.findall(r"^```(\w+)\n(.*?)^```$", document, re.MULTILINE | re.DOTALL))
    (project / "source.jsonl").write_text(blocks["jsonl"], encoding="utf-8")
    (project / "facts.json").write_text(blocks["json"], encoding="utf-8")

    result = _run(skill, project, *_pack_args(500))

    assert result.returncode == 0, result.stderr
    assert result.stdout == blocks["text"]
    assert "facts dropped: 1;" in result.stderr
