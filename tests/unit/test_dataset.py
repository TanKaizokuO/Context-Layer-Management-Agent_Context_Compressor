import copy
import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from ctxlayer import cli
from ctxlayer.errors import DatasetError
from ctxlayer.eval import dataset

BENCH = Path(__file__).resolve().parents[2] / "bench"
Data = dict[str, Any]

# One (category, scorer, gold) per script turn s01-s09.
FACTS: tuple[tuple[str, str, Any], ...] = (
    ("constraint", "keywords", {"all_of": [["kestrel"]]}),
    ("decision", "keywords", {"all_of": [["lantern"]]}),
    ("rationale", "keywords", {"all_of": [["marigold"]]}),
    ("value", "exact", ["obsidian"]),
    ("value", "number", {"value": "55555", "units": []}),
    ("outcome", "keywords", {"all_of": [["pelican"]]}),
    ("superseded", "exact", ["zebra"]),
    ("negative", "keywords", {"all_of": [["quartz"]]}),
    ("relation", "keywords", {"all_of": [["saffron"]]}),
)
WORDS = (
    "kestrel",
    "lantern",
    "marigold",
    "obsidian",
    "55555",
    "pelican",
    "zebra",
    "quartz",
    "saffron",
)


def valid() -> Data:
    """A small scenario that passes every lint rule."""
    script = [
        {
            "id": f"s{n:02d}",
            "role": "tool" if n == 5 else "user",
            "content": f"Item {n} is {word}.",
        }
        for n, word in enumerate(WORDS, start=1)
    ]
    insert: list[Data] = [
        {"after": f"s{n:02d}", "generator": "log", "label": "svc"} for n in range(1, 9)
    ]
    insert.append({"into": "s05", "generator": "log", "label": "svc"})
    probes = [
        {
            "id": f"q{n}",
            "category": category,
            "question": f"What is item {n}?",
            "scorer": scorer,
            "gold": copy.deepcopy(gold),
            "wrong_values": ["walrus"] if category == "superseded" else [],
            "evidence_turns": [f"s{n:02d}"],
        }
        for n, (category, scorer, gold) in enumerate(FACTS, start=1)
    ]
    probes.append(
        {
            "id": "q10",
            "category": "abstain",
            "question": "What was never said?",
            "scorer": None,
            "gold": None,
            "wrong_values": [],
            "evidence_turns": [],
        }
    )
    return {
        "id": "fixture",
        "domain": "bug hunt",
        "script": script,
        "noise": {"seed": 3, "target_tokens": 7000, "insert": insert},
        "probes": probes,
    }


def rules(data: Data) -> set[str]:
    return {issue.rule for issue in dataset.lint_scenario(dataset.scenario_from_dict(data))}


def probe(data: Data, number: int) -> Data:
    found: Data = data["probes"][number - 1]
    return found


def turn(data: Data, number: int) -> Data:
    found: Data = data["script"][number - 1]
    return found


def cue_every_turn(data: Data) -> None:
    for item in data["script"][1:]:
        item["content"] += " Remember this."


BREAKS: dict[str, Callable[[Data], None]] = {
    "probe-set": lambda d: probe(d, 1).update(category="decision"),
    "evidence-ref": lambda d: probe(d, 1).update(evidence_turns=["s99"]),
    "evidence-gold": lambda d: probe(d, 4).update(evidence_turns=["s04", "s03"]),
    "keyword-evidence": lambda d: turn(d, 1).update(content="Item 1 is unnamed."),
    "question-leak": lambda d: probe(d, 1).update(question="Is item 1 next to the lantern?"),
    "noise-leak": lambda d: probe(d, 7)["wrong_values"].append("heartbeat"),
    "abstain-evidence": lambda d: probe(d, 10).update(evidence_turns=["s01"]),
    "superseded-wrong-values": lambda d: probe(d, 7).update(wrong_values=[]),
    "wrong-in-gold": lambda d: probe(d, 7)["wrong_values"].append("zebra"),
    "token-range": lambda d: d["noise"].update(target_tokens=2000),
    # Noise only after the last turn leaves every fact at the start.
    "evidence-spread": lambda d: d["noise"].update(
        insert=[
            {"into": "s05", "generator": "log", "label": "svc"},
            *[{"after": "s09", "generator": "log", "label": "svc"}] * 8,
        ]
    ),
    "noisy-only": lambda d: turn(d, 6).update(content="Item 6 is pelican, then 55555."),
    "in-passing": cue_every_turn,
}


def test_fixture_passes() -> None:
    assert rules(valid()) == set()


@pytest.mark.parametrize("rule", BREAKS)
def test_lint_rule_rejects(rule: str) -> None:
    data = valid()
    BREAKS[rule](data)
    assert rules(data) == {rule}


def test_noise_containing_a_gold_alias_is_rejected() -> None:
    data = valid()
    probe(data, 1)["gold"]["all_of"][0].append("metrics flushed")
    assert rules(data) == {"noise-leak"}


def test_dataset_shape_rejects_a_wrong_set() -> None:
    issues = dataset.lint_dataset([("dev", dataset.scenario_from_dict(valid()))])
    assert {issue.rule for issue in issues} == {"dataset-shape"}
    assert len(issues) == 3


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: probe(d, 1).update(category="mood"), "unknown category"),
        (lambda d: probe(d, 1).update(scorer="judge"), "unknown scorer"),
        (lambda d: probe(d, 10).update(scorer="exact"), "abstain takes no"),
        (lambda d: probe(d, 5)["gold"].update(value="1,000"), "plain number"),
        (lambda d: probe(d, 4).update(gold=["one " * 13]), "more than 12 tokens"),
        (lambda d: probe(d, 1).pop("question"), "missing or badly typed"),
        (lambda d: probe(d, 2).update(id="q1"), "duplicate probe id"),
        (lambda d: turn(d, 2).update(id="s01"), "duplicate script turn id"),
        (lambda d: d["noise"]["insert"][0].update(generator="poetry"), "unknown generator"),
        (lambda d: d["noise"]["insert"][0].update(after="s99"), "unknown turn"),
        (lambda d: d["noise"]["insert"][-1].update(into="s01"), "needs a tool turn"),
    ],
)
def test_bad_structure_raises(change: Callable[[Data], None], message: str) -> None:
    data = valid()
    change(data)
    with pytest.raises(DatasetError, match=message):
        dataset.scenario_from_dict(data)


@pytest.mark.parametrize(
    ("text", "value", "found"),
    [
        ("it took 45s", "45", True),
        ("2,418,377 rows", "2418377", True),
        ("version 4.2", "4", False),
        ("ref a1438", "438", False),
        ("The  Bullet\nTrain.", "bullet train", True),
        ("trailing", "rail", False),
    ],
)
def test_contains(text: str, value: str, found: bool) -> None:
    assert dataset.contains(text, value) is found


def test_render_numbers_turns_and_pads_tool_output() -> None:
    rendered = dataset.render(dataset.scenario_from_dict(valid()))
    turns = rendered.transcript.turns
    assert [item.id for item in turns] == [f"t{n:04d}" for n in range(1, len(turns) + 1)]
    padded = next(item for item in turns if item.id == rendered.turn_ids["s05"])
    assert "Item 5 is 55555." in padded.content
    assert not padded.content.startswith("Item 5")
    assert not padded.content.endswith("55555.")


def test_seed_decides_the_bytes() -> None:
    data = valid()
    first = dataset.render(dataset.scenario_from_dict(data)).text()
    assert dataset.render(dataset.scenario_from_dict(data)).text() == first
    data["noise"]["seed"] = 4
    assert dataset.render(dataset.scenario_from_dict(data)).text() != first


def test_the_benchmark_passes_lint() -> None:
    loaded = dataset.load_dataset(BENCH)
    assert [str(issue) for issue in dataset.lint_dataset(loaded)] == []
    assert len(loaded) == 8
    assert sum(len(scenario.probes) for _, scenario in loaded) == 80


def test_rendering_is_the_same_in_a_new_process() -> None:
    code = (
        "import json, sys; from pathlib import Path; from ctxlayer.eval import dataset; "
        "print(json.dumps(dataset.current_hashes(Path(sys.argv[1]))))"
    )
    outputs = [
        subprocess.run(
            [sys.executable, "-c", code, str(BENCH)],
            env={"PYTHONHASHSEED": seed},
            capture_output=True,
            check=True,
            text=True,
        ).stdout
        for seed in ("1", "2")
    ]
    assert outputs[0] == outputs[1]
    assert json.loads(outputs[0]) == dataset.read_frozen(BENCH)["scenarios"]


def test_frozen_hashes_match() -> None:
    assert dataset.frozen_mismatches(BENCH) == []
    assert dataset.read_frozen(BENCH)["dataset_version"] == 1


def test_freeze_refuses_changes_without_a_version_bump(tmp_path: Path) -> None:
    bench = tmp_path / "bench"
    shutil.copytree(BENCH, bench)
    frozen = dataset.freeze(bench).read_bytes()
    assert frozen == (BENCH / dataset.FROZEN_NAME).read_bytes()

    changed = sorted((bench / "scenarios" / "dev").glob("*.json"))[0]
    changed.write_text(changed.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert dataset.frozen_mismatches(bench) == [f"dev/{changed.stem}: changed"]
    with pytest.raises(DatasetError, match="bump DATASET_VERSION"):
        dataset.freeze(bench)

    changed.unlink()
    assert dataset.frozen_mismatches(bench) == [f"dev/{changed.stem}: missing"]
    with pytest.raises(DatasetError, match="lint found"):
        dataset.freeze(bench)


def test_cli_lint_stats_freeze(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bench = tmp_path / "bench"
    shutil.copytree(BENCH / "scenarios", bench / "scenarios")
    where = ["--bench-dir", str(bench)]

    assert cli.main(["bench", "lint", *where]) == 0
    assert "lint: 8 scenarios, 0 issues" in capsys.readouterr().out
    assert cli.main(["bench", "stats", *where]) == 0
    assert "frozen: not yet" in capsys.readouterr().out
    assert cli.main(["bench", "freeze", *where]) == 0
    capsys.readouterr()
    assert cli.main(["bench", "stats", *where]) == 0
    out = capsys.readouterr().out
    assert "transcripts: 8\nprobes: 80\n" in out
    assert "frozen: hashes match" in out

    sorted((bench / "scenarios" / "test").glob("*.json"))[0].unlink()
    assert cli.main(["bench", "lint", *where]) == 1
    assert "dataset-shape" in capsys.readouterr().out
    assert cli.main(["bench", "lint", "--bench-dir", str(tmp_path / "none")]) == 2
