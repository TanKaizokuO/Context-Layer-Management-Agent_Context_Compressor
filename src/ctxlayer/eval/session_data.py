"""The two-session scenarios of the cross-session evaluation: load, lint and freeze.

A scenario file in `bench/sessions/` holds `id`, `domain`, `budget_tokens`, two `sessions` (each
a `script` and `noise`, as in `eval/dataset.py`) and `probes`. A probe is one of `dataset.Probe`
whose category says which session states its fact, and whose `evidence_turns` are turns of that
session: `session1` (only the first), `changed` (the second replaces what the first said),
`session2` (only the second) or `abstain` (neither).

The frozen hashes are the `sessions` section of `bench/FROZEN.json`, beside the synthetic ones.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ctxlayer.errors import DatasetError
from ctxlayer.eval import dataset
from ctxlayer.tokens import HeuristicCounter

SESSIONS_VERSION = 1
FOLDER = "sessions"
CATEGORIES = ("session1", "changed", "session2", "abstain")
PROBE_COUNTS = {"session1": 5, "changed": 5, "session2": 5, "abstain": 2}
# Session 2 must fit the budget with room to spare, so that the condition which reads it as it is
# loses nothing to a cut. The heuristic count stands in for the benchmark's tokenizer here.
MAX_SHARE_OF_BUDGET = 0.8


@dataclass(frozen=True)
class SessionScenario:
    id: str
    budget_tokens: int
    sessions: tuple[dataset.Rendered, dataset.Rendered]
    scripts: tuple[dataset.Scenario, dataset.Scenario]
    probes: tuple[dataset.Probe, ...]


def scenario_paths(bench_dir: Path) -> list[Path]:
    return sorted((bench_dir / FOLDER).glob("*.json"))


def load_scenario(path: Path) -> SessionScenario:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["id"] != path.stem:
            raise DatasetError(f"id {data['id']!r} does not match the file name")
        budget = data["budget_tokens"]
        if not isinstance(budget, int) or budget < 1:
            raise DatasetError("budget_tokens must be a positive whole number")
        if len(data["sessions"]) != 2:
            raise DatasetError("need exactly two sessions")
        first, second = (
            dataset.scenario_from_dict(
                {
                    "id": f"{data['id']}-s{number}",
                    "domain": data["domain"],
                    "script": session["script"],
                    "noise": session["noise"],
                    "probes": [],
                }
            )
            for number, session in enumerate(data["sessions"], start=1)
        )
        probes = tuple(dataset.probe_from_dict(probe, CATEGORIES) for probe in data["probes"])
        if len({probe.id for probe in probes}) != len(probes):
            raise DatasetError("duplicate probe id")
    except (OSError, ValueError, KeyError, TypeError, DatasetError) as error:
        raise DatasetError(f"{path}: {error}") from error
    rendered = (dataset.render(first), dataset.render(second))
    return SessionScenario(data["id"], budget, rendered, (first, second), probes)


def load_scenarios(bench_dir: Path) -> list[SessionScenario]:
    found = [load_scenario(path) for path in scenario_paths(bench_dir)]
    if not found:
        raise DatasetError(f"no session scenarios under {bench_dir / FOLDER}")
    return found


# Linting


def _home(category: str) -> int:
    """The index of the session whose turns are the evidence of a probe of this category."""
    return 0 if category == "session1" else 1


def _states(text: str, probe: dataset.Probe) -> bool:
    return any(dataset.contains(text, alias) for alias in probe.aliases())


def _lint_probe(probe: dataset.Probe, scripts: list[dict[str, str]]) -> list[tuple[str, str]]:
    if probe.category == "abstain":
        if probe.evidence_turns:
            return [("abstain-evidence", f"{probe.id}: abstain probe has evidence")]
        return []
    home = _home(probe.category)
    turns = scripts[home]
    unknown = [turn for turn in probe.evidence_turns if turn not in turns]
    if unknown or not probe.evidence_turns:
        return [("evidence-ref", f"{probe.id}: no such turns in session {home + 1}: {unknown}")]
    issues: list[tuple[str, str]] = []
    evidence = "\n".join(turns[turn] for turn in probe.evidence_turns)
    if probe.scorer == "keywords":
        for group in probe.gold["all_of"]:
            if not any(dataset.contains(evidence, alias) for alias in group):
                issues.append(("keyword-evidence", f"{probe.id}: no {group} in evidence"))
    else:
        for turn in probe.evidence_turns:
            if not _states(turns[turn], probe):
                issues.append(("evidence-gold", f"{probe.id}: {turn} lacks the gold value"))
    if _states("\n".join(scripts[1 - home].values()), probe):
        issues.append(("other-session", f"{probe.id}: session {2 - home} states the gold value"))
    if probe.category == "changed":
        before = "\n".join(scripts[0].values())
        if not any(dataset.contains(before, wrong) for wrong in probe.wrong_values):
            issues.append(("old-value", f"{probe.id}: session 1 states no old value"))
    for wrong in probe.wrong_values:
        if any(dataset.contains(alias, wrong) for alias in probe.aliases()):
            issues.append(("wrong-in-gold", f"{probe.id}: {wrong!r} is part of a gold alias"))
    return issues


def lint_scenario(scenario: SessionScenario) -> list[dataset.Issue]:
    issues: list[tuple[str, str]] = []
    counts = Counter(probe.category for probe in scenario.probes)
    if dict(counts) != PROBE_COUNTS:
        issues.append(("probe-set", f"need {PROBE_COUNTS}: {dict(counts)}"))
    scripts = [{turn.id: turn.content for turn in script.script} for script in scenario.scripts]
    for probe in scenario.probes:
        issues += _lint_probe(probe, scripts)
        for alias in (alias for other in scenario.probes for alias in other.aliases()):
            if dataset.contains(probe.question, alias):
                issues.append(("question-leak", f"{probe.id}: question contains {alias!r}"))
    values = {
        value for probe in scenario.probes for value in (*probe.aliases(), *probe.wrong_values)
    }
    filler = "\n".join(text for rendered in scenario.sessions for text in rendered.noise)
    issues += [
        ("noise-leak", f"noise contains {value!r}")
        for value in sorted(values)
        if dataset.contains(filler, value)
    ]
    size = HeuristicCounter().count(scenario.sessions[1].text())
    if size > scenario.budget_tokens * MAX_SHARE_OF_BUDGET:
        issues.append(("budget", f"session 2 takes {size} of {scenario.budget_tokens} tokens"))
    return [dataset.Issue(scenario.id, rule, message) for rule, message in issues]


# Freezing


def current_hashes(bench_dir: Path) -> dict[str, dict[str, str]]:
    """Hashes of every scenario file and of both rendered sessions, keyed by id."""
    hashes = {}
    for path in scenario_paths(bench_dir):
        scenario = load_scenario(path)
        text = "\n\n".join(rendered.text() for rendered in scenario.sessions)
        hashes[path.stem] = {
            "file_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "rendered_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }
    return hashes


def _section(bench_dir: Path) -> Mapping[str, Any] | None:
    section = dataset.read_frozen(bench_dir).get("sessions")
    if section is None:
        return None
    if not isinstance(section, Mapping) or not isinstance(section.get("scenarios"), Mapping):
        raise DatasetError(f"the sessions section of {dataset.FROZEN_NAME} is malformed")
    return section


def frozen_mismatches(bench_dir: Path) -> list[str]:
    """What differs between the files on disk and the frozen section; empty if nothing does."""
    section = _section(bench_dir)
    if section is None:
        return ["sessions: not frozen"]
    now = current_hashes(bench_dir)
    then = section["scenarios"]
    problems = []
    if section.get("version") != SESSIONS_VERSION:
        problems.append(f"sessions version is {section.get('version')}, code {SESSIONS_VERSION}")
    for key in sorted(set(then) | set(now)):
        if key not in now:
            problems.append(f"{key}: missing")
        elif key not in then:
            problems.append(f"{key}: not frozen")
        elif then[key] != now[key]:
            problems.append(f"{key}: changed")
    return problems


def frozen_sha256(bench_dir: Path) -> str:
    """The hash that names the frozen sessions section."""
    return hashlib.sha256(json.dumps(_section(bench_dir), sort_keys=True).encode()).hexdigest()


def freeze(bench_dir: Path) -> Path:
    """Write the `sessions` section, leaving the rest of `FROZEN.json` as it is.

    Refuses a lint failure, and a change without a version bump.
    """
    issues = [issue for scenario in load_scenarios(bench_dir) for issue in lint_scenario(scenario)]
    if issues:
        raise DatasetError("lint failed: " + "; ".join(map(str, issues)))
    frozen = dataset.read_frozen(bench_dir)
    hashes = current_hashes(bench_dir)
    section = _section(bench_dir)
    if (
        section is not None
        and section["scenarios"] != hashes
        and section.get("version") == SESSIONS_VERSION
    ):
        raise DatasetError("frozen session data changed; bump SESSIONS_VERSION and re-run")
    frozen["sessions"] = {"version": SESSIONS_VERSION, "scenarios": hashes}
    path = bench_dir / dataset.FROZEN_NAME
    path.write_text(json.dumps(frozen, indent=2) + "\n", encoding="utf-8")
    return path
