"""Two agent sessions as two processes, offline: what one saves, the next one loads.

Then two processes that save to one session at the same time.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from ctxlayer.memory.sessions import Sessions
from ctxlayer.memory.store import MemoryStore
from ctxlayer.types import Budget

ROOT = Path(__file__).resolve().parents[2]
CLI = [sys.executable, "-c", "import sys; from ctxlayer import cli; sys.exit(cli.main())"]
# -I -S: the skill's own copy and the standard library only.
SKILL = [sys.executable, "-I", "-S", str(ROOT / "skills/compress-context/scripts/ctx.py")]


def _fact(id, kind, text, turn, quote, **changes):
    return {
        "id": id,
        "kind": kind,
        "text": text,
        "source_turns": [f"t{turn:04d}"],
        "quote": quote,
        **changes,
    }


def _write(folder, turns, facts, **extra):
    folder.mkdir()
    lines = (json.dumps({"role": "user", "content": text}) + "\n" for text in turns)
    (folder / "source.jsonl").write_text("".join(lines), encoding="utf-8")
    (folder / "facts.json").write_text(json.dumps({"facts": facts, **extra}), encoding="utf-8")
    return ["--facts", "facts.json", "--source", "source.jsonl"]


@pytest.mark.parametrize("command", (CLI, SKILL), ids=("cli", "skill"))
def test_a_second_session_sees_and_changes_what_the_first_saved(tmp_path, command):
    env = {"CTXLAYER_HOME": str(tmp_path / "store"), "HOME": str(tmp_path / "home")}

    def run(folder, *args):
        result = subprocess.run(
            [*command, "session", *args],
            cwd=folder,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        return result.stdout

    first = tmp_path / "first"
    files = _write(
        first,
        ["Never write to the prod database.", "The timeout is 30 s."],
        [
            _fact("f1", "constraint", "Never write to prod", 1, "Never write to the prod database"),
            _fact("f2", "value", "The timeout is 30 s", 2, "The timeout is 30 s"),
        ],
    )
    run(first, "save", "export", *files)

    second = tmp_path / "second"
    second.mkdir()
    loaded = run(second, "load", "export", "--budget", "500", "--ids")
    assert "The timeout is 30 s (s1:t0002) id=" in loaded
    old_id = loaded.split("(s1:t0002) id=")[1].split("\n")[0]

    third = tmp_path / "third"
    files = _write(
        third,
        ["Raise the timeout to 60 s."],
        [_fact("f1", "value", "The timeout is 60 s", 1, "Raise the timeout to 60 s")],
        supersedes={old_id: "f1"},
    )
    run(third, "save", "export", *files)

    final = run(second, "load", "export", "--budget", "500")
    assert final.split("\n")[2:-2] == [
        "- [constraint] Never write to prod (s1:t0001)",
        "- [value] The timeout is 60 s (s2:t0001)",
    ]
    assert run(second, "list") == "export\t3 facts from 2 sources\n"


# Each process waits for a line on stdin, so both start saving together.
WRITER = """
import sys
from ctxlayer.ledger.model import Fact
from ctxlayer.memory.sessions import open_sessions
from ctxlayer.types import Transcript, Turn

who, count = sys.argv[1], int(sys.argv[2])
sessions = open_sessions()
print("ready", flush=True)
sys.stdin.readline()
for n in range(count):
    text = f"writer {who} step {n}"
    source = Transcript("s", (Turn("t0001", "user", text),))
    sessions.save("shared", [Fact("f1", "state", text, ("t0001",), text)], source)
"""


def test_two_processes_that_save_to_one_session_lose_nothing(tmp_path):
    env = {"CTXLAYER_HOME": str(tmp_path / "store"), "HOME": str(tmp_path / "home")}
    count = 40
    writers = [
        subprocess.Popen(
            [sys.executable, "-c", WRITER, who, str(count)],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for who in ("a", "b")
    ]
    try:
        for writer in writers:
            assert writer.stdout is not None and writer.stdout.readline() == "ready\n"
        for writer in writers:
            assert writer.stdin is not None
            writer.stdin.write("go\n")
            writer.stdin.flush()
        for writer in writers:
            _, errors = writer.communicate(timeout=60)
            assert writer.returncode == 0, errors
    finally:
        for writer in writers:
            writer.kill()

    sessions = Sessions(MemoryStore(tmp_path / "store"))
    loaded = sessions.load("shared", Budget(100_000)).text
    missing = [
        f"{who} {n}"
        for who in ("a", "b")
        for n in range(count)
        if f"writer {who} step {n} (" not in loaded
    ]
    assert missing == []
    assert sessions.summaries()[0].sources == 2 * count
