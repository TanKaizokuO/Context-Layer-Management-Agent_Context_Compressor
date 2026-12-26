"""The synthetic benchmark: load, render, lint and freeze scenarios.

A scenario file holds one agent session:

- `id` (the file name without `.json`), `domain`
- `script`: hand-written turns `{"id", "role", "content", "name"?}`
- `noise`: `{"seed", "target_tokens", "insert": [...]}`. Each insertion names a `generator` and
  either `after` (new turns follow that script turn) or `into` (lines surround the content of that
  script tool turn). `label` flavours the lines; `chat` takes `pairs` instead.
- `probes`: `{"id", "category", "question", "scorer", "gold", "wrong_values", "evidence_turns"}`.
  `gold` depends on `scorer`: `exact` a list of aliases; `number` `{"value", "units"}`;
  `keywords` `{"all_of": [[alias, ...], ...]}`. An `abstain` probe has scorer and gold `null`.

Rendered turns are numbered `t0001` onwards, so nothing tells noise from script.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ctxlayer.errors import DatasetError
from ctxlayer.eval import noise
from ctxlayer.tokens import HeuristicCounter
from ctxlayer.types import ROLES, Transcript, Turn, default_turn_id

DATASET_VERSION = 1
FROZEN_NAME = "FROZEN.json"
SPLITS = {"dev": 3, "test": 5}
CATEGORIES = (
    "constraint",
    "decision",
    "rationale",
    "value",
    "outcome",
    "superseded",
    "negative",
    "relation",
    "abstain",
)
PROBE_COUNTS = {category: 2 if category == "value" else 1 for category in CATEGORIES}
SCORERS = ("exact", "number", "keywords")
DOMAINS = (
    "bug hunt",
    "data migration",
    "trip planning",
    "incident response",
    "research review",
    "API design",
    "refactor",
    "vendor comparison",
)
NON_CODING_DOMAINS = frozenset({"trip planning", "research review", "vendor comparison"})
MIN_NON_CODING = 3
TOKEN_RANGE = (6000, 10000)
MAX_EXACT_TOKENS = 12
MIN_PER_THIRD = 2
MIN_IN_PASSING = 2
CUE_WORDS = re.compile(
    r"\b(important|importantly|remember|don't forget|do not forget|note that|crucial|critical|"
    r"key point|bear in mind|keep in mind)\b"
)
_COUNTER = HeuristicCounter()


@dataclass(frozen=True)
class Insertion:
    generator: str
    anchor: str
    inside: bool
    label: str = ""
    pairs: int = 0


@dataclass(frozen=True)
class Probe:
    id: str
    category: str
    question: str
    scorer: str | None
    gold: Any
    wrong_values: tuple[str, ...]
    evidence_turns: tuple[str, ...]

    def aliases(self) -> tuple[str, ...]:
        """Every gold string: exact aliases, the number, or all keyword aliases."""
        if self.scorer == "exact":
            return tuple(self.gold)
        if self.scorer == "number":
            return (self.gold["value"],)
        if self.scorer == "keywords":
            return tuple(alias for group in self.gold["all_of"] for alias in group)
        return ()


@dataclass(frozen=True)
class Scenario:
    id: str
    domain: str
    script: tuple[Turn, ...]
    seed: int
    target_tokens: int
    insertions: tuple[Insertion, ...]
    probes: tuple[Probe, ...]


@dataclass(frozen=True)
class Rendered:
    transcript: Transcript
    noise: tuple[str, ...]
    """Every generated text, without any script content."""
    turn_ids: Mapping[str, str]
    """Script turn id to rendered turn id."""

    def text(self) -> str:
        return self.transcript.render()

    def tokens(self) -> int:
        return _COUNTER.count(self.text())


@dataclass(frozen=True)
class Issue:
    scenario: str
    rule: str
    message: str

    def __str__(self) -> str:
        return f"{self.scenario}: {self.rule}: {self.message}"


# Loading


def _need(condition: bool, message: str) -> None:
    if not condition:
        raise DatasetError(message)


def _strings(value: Any, what: str, *, empty_ok: bool = False) -> tuple[str, ...]:
    _need(isinstance(value, list), f"{what} must be a list")
    _need(empty_ok or bool(value), f"{what} must not be empty")
    _need(all(isinstance(item, str) and normalise(item) for item in value), f"{what}: bad string")
    return tuple(value)


def probe_from_dict(data: Mapping[str, Any], categories: tuple[str, ...] = CATEGORIES) -> Probe:
    probe_id = data["id"]
    where = f"probe {probe_id}"
    category, scorer, gold = data["category"], data["scorer"], data["gold"]
    _need(category in categories, f"{where}: unknown category {category!r}")
    _need(isinstance(data["question"], str) and bool(data["question"]), f"{where}: no question")
    if category == "abstain":
        _need(scorer is None and gold is None, f"{where}: abstain takes no scorer or gold")
    else:
        _need(scorer in SCORERS, f"{where}: unknown scorer {scorer!r}")
    if scorer == "exact":
        _strings(gold, f"{where}: gold")
        _need(
            all(len(normalise(alias).split()) <= MAX_EXACT_TOKENS for alias in gold),
            f"{where}: an exact alias has more than {MAX_EXACT_TOKENS} tokens",
        )
    elif scorer == "number":
        _need(isinstance(gold, dict) and set(gold) == {"value", "units"}, f"{where}: bad gold")
        _need(
            isinstance(gold["value"], str)
            and re.fullmatch(r"-?\d+(\.\d+)?", gold["value"]) is not None,
            f"{where}: gold value must be a plain number string",
        )
        _strings(gold["units"], f"{where}: units", empty_ok=True)
    elif scorer == "keywords":
        _need(isinstance(gold, dict) and set(gold) == {"all_of"}, f"{where}: bad gold")
        _need(isinstance(gold["all_of"], list) and bool(gold["all_of"]), f"{where}: empty all_of")
        for group in gold["all_of"]:
            _strings(group, f"{where}: all_of group")
    return Probe(
        id=probe_id,
        category=category,
        question=data["question"],
        scorer=scorer,
        gold=gold,
        wrong_values=_strings(data["wrong_values"], f"{where}: wrong_values", empty_ok=True),
        evidence_turns=_strings(data["evidence_turns"], f"{where}: evidence_turns", empty_ok=True),
    )


def _insertion(data: Mapping[str, Any], roles: Mapping[str, str]) -> Insertion:
    generator = data["generator"]
    _need(generator in noise.GENERATORS, f"unknown generator {generator!r}")
    _need(("after" in data) != ("into" in data), "an insertion needs exactly one of after, into")
    inside = "into" in data
    anchor = data["into"] if inside else data["after"]
    _need(anchor in roles, f"insertion at unknown turn {anchor!r}")
    if generator == noise.CHAT:
        pairs = data["pairs"]
        _need(not inside, "chat cannot go inside a turn")
        _need(isinstance(pairs, int) and 1 <= pairs <= noise.MAX_CHAT_PAIRS, "bad chat pairs")
        return Insertion(generator, anchor, inside, pairs=pairs)
    _need(not inside or roles[anchor] == "tool", f"into needs a tool turn: {anchor}")
    _need(isinstance(data["label"], str) and bool(data["label"]), "an insertion needs a label")
    return Insertion(generator, anchor, inside, label=data["label"])


def scenario_from_dict(data: Mapping[str, Any]) -> Scenario:
    """Build a scenario, checking its structure. Content rules are `lint_scenario`'s job."""
    try:
        script = tuple(Turn.from_dict(turn) for turn in data["script"])
        roles = {turn.id: turn.role for turn in script}
        _need(len(roles) == len(script), "duplicate script turn id")
        _need(set(roles.values()) <= set(ROLES), "bad role")
        spec = data["noise"]
        _need(isinstance(spec["seed"], int), "noise seed must be a whole number")
        _need(isinstance(spec["target_tokens"], int), "target_tokens must be a whole number")
        probes = tuple(probe_from_dict(probe) for probe in data["probes"])
        _need(len({probe.id for probe in probes}) == len(probes), "duplicate probe id")
        return Scenario(
            id=data["id"],
            domain=data["domain"],
            script=script,
            seed=spec["seed"],
            target_tokens=spec["target_tokens"],
            insertions=tuple(_insertion(item, roles) for item in spec["insert"]),
            probes=probes,
        )
    except (KeyError, TypeError) as error:
        raise DatasetError(f"missing or badly typed field: {error}") from error


def load_scenario(path: Path) -> Scenario:
    try:
        scenario = scenario_from_dict(json.loads(path.read_text(encoding="utf-8")))
        _need(scenario.id == path.stem, f"id {scenario.id!r} does not match the file name")
    except (OSError, ValueError, DatasetError) as error:
        raise DatasetError(f"{path}: {error}") from error
    return scenario


def scenario_paths(bench_dir: Path) -> list[tuple[str, Path]]:
    """(split, path) for every scenario file, dev first, by name."""
    return [
        (split, path)
        for split in SPLITS
        for path in sorted((bench_dir / "scenarios" / split).glob("*.json"))
    ]


def load_dataset(bench_dir: Path) -> list[tuple[str, Scenario]]:
    found = [(split, load_scenario(path)) for split, path in scenario_paths(bench_dir)]
    _need(bool(found), f"no scenarios under {bench_dir / 'scenarios'}")
    return found


# Rendering


def render(scenario: Scenario) -> Rendered:
    """The script plus seeded noise, about `target_tokens` long. Same seed, same bytes."""
    rngs = [random.Random(f"{scenario.seed}:{i}") for i in range(len(scenario.insertions))]
    chats = {
        index: noise.chat(rngs[index], item.pairs)
        for index, item in enumerate(scenario.insertions)
        if item.generator == noise.CHAT
    }
    used = len(Transcript(scenario.id, scenario.script).render().encode("utf-8"))
    used += sum(len(f"{u}{a}".encode()) for pairs in chats.values() for u, a in pairs)
    bulk = len(scenario.insertions) - len(chats)
    share = max(0, scenario.target_tokens * 4 - used) // bulk if bulk else 0

    turns: list[tuple[str, str, str | None]] = []
    generated: list[str] = []
    turn_ids: dict[str, str] = {}
    for turn in scenario.script:
        content = turn.content
        following: list[tuple[str, str, str | None]] = []
        for index, item in enumerate(scenario.insertions):
            if item.anchor != turn.id:
                continue
            if item.generator == noise.CHAT:
                for user, assistant in chats[index]:
                    following += [("user", user, None), ("assistant", assistant, None)]
                    generated += [user, assistant]
                continue
            out = noise.lines(item.generator, rngs[index], item.label, share)
            if item.inside:
                cut = len(out) * rngs[index].randint(35, 65) // 100
                head, tail = "\n".join(out[:cut]), "\n".join(out[cut:])
                content = "\n".join(part for part in (head, content, tail) if part)
                generated += [head, tail]
            else:
                block = "\n".join(out)
                following.append(("tool", block, item.generator))
                generated.append(block)
        turn_ids[turn.id] = default_turn_id(len(turns) + 1)
        turns.append((turn.role, content, turn.name))
        turns += following
    transcript = Transcript(
        scenario.id,
        tuple(
            Turn(default_turn_id(position), role, content, name=name)
            for position, (role, content, name) in enumerate(turns, start=1)
        ),
    )
    return Rendered(transcript, tuple(generated), turn_ids)


# Linting


def fold(text: str) -> str:
    """NFKC, casefold, one space between words, no thousands separators."""
    folded = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", folded)


def normalise(text: str) -> str:
    """`fold`, then no outer punctuation and no leading article."""
    return re.sub(r"^(a|an|the) ", "", fold(text).strip(" .,;:!?\"'`()[]{}"))


def contains(text: str, value: str) -> bool:
    """True if `value` occurs in `text` as whole words, after normalising both."""
    needle = normalise(value)
    if re.fullmatch(r"-?\d+(\.\d+)?", needle):
        # A unit may touch a number ("45s"); another digit or a decimal part may not.
        pattern = rf"(?<![\d.]){re.escape(needle)}(?!\d|\.\d)"
    else:
        pattern = rf"(?<![^\W_]){re.escape(needle)}(?![^\W_])"
    return re.search(pattern, normalise(text)) is not None


def _lint_probe_set(scenario: Scenario) -> list[tuple[str, str]]:
    counts = Counter(probe.category for probe in scenario.probes)
    if dict(counts) != PROBE_COUNTS:
        return [("probe-set", f"need 2 value probes and 1 of each other category: {dict(counts)}")]
    return []


def _lint_probes(scenario: Scenario) -> list[tuple[str, str]]:
    issues: list[tuple[str, str]] = []
    content = {turn.id: turn.content for turn in scenario.script}
    aliases = [alias for probe in scenario.probes for alias in probe.aliases()]
    for probe in scenario.probes:
        unknown = [turn for turn in probe.evidence_turns if turn not in content]
        if unknown:
            issues.append(("evidence-ref", f"{probe.id}: unknown turns {unknown}"))
            continue
        for alias in aliases:
            if contains(probe.question, alias):
                issues.append(("question-leak", f"{probe.id}: question contains {alias!r}"))
        if probe.category == "abstain":
            if probe.evidence_turns:
                issues.append(("abstain-evidence", f"{probe.id}: abstain probe has evidence"))
            continue
        if not probe.evidence_turns:
            issues.append(("evidence-ref", f"{probe.id}: no evidence turns"))
            continue
        if probe.category == "superseded" and not probe.wrong_values:
            issues.append(("superseded-wrong-values", f"{probe.id}: no wrong_values"))
        for wrong in probe.wrong_values:
            if any(contains(alias, wrong) for alias in probe.aliases()):
                issues.append(("wrong-in-gold", f"{probe.id}: {wrong!r} is part of a gold alias"))
        if probe.scorer in ("exact", "number"):
            for turn in probe.evidence_turns:
                if not any(contains(content[turn], alias) for alias in probe.aliases()):
                    issues.append(("evidence-gold", f"{probe.id}: {turn} lacks the gold value"))
        else:
            evidence = "\n".join(content[turn] for turn in probe.evidence_turns)
            for group in probe.gold["all_of"]:
                if not any(contains(evidence, alias) for alias in group):
                    issues.append(("keyword-evidence", f"{probe.id}: no {group} in evidence"))
    return issues


def _lint_noise(scenario: Scenario, rendered: Rendered) -> list[tuple[str, str]]:
    text = "\n".join(rendered.noise)
    values = {
        value for probe in scenario.probes for value in (*probe.aliases(), *probe.wrong_values)
    }
    return [
        ("noise-leak", f"noise contains {value!r}")
        for value in sorted(values)
        if contains(text, value)
    ]


def _in_noisy_output_only(scenario: Scenario, probe: Probe) -> bool:
    """Is the value stated only in script tool turns that noise surrounds?"""
    noisy = {item.anchor for item in scenario.insertions if item.inside}
    if probe.scorer not in ("exact", "number") or not probe.evidence_turns:
        return False
    if not set(probe.evidence_turns) <= noisy:
        return False
    return not any(
        contains(turn.content, alias)
        for turn in scenario.script
        if turn.id not in probe.evidence_turns
        for alias in probe.aliases()
    )


def _lint_placement(scenario: Scenario, rendered: Rendered) -> list[tuple[str, str]]:
    issues: list[tuple[str, str]] = []
    low, high = TOKEN_RANGE
    if not low <= rendered.tokens() <= high:
        issues.append(("token-range", f"{rendered.tokens()} tokens, need {low}-{high}"))

    # Which third of the rendered text each script turn starts in.
    text = rendered.text()
    thirds = {
        script_id: min(2, 3 * text.index(f"[{turn_id} ") // len(text))
        for script_id, turn_id in rendered.turn_ids.items()
    }
    probes = [p for p in scenario.probes if p.category != "abstain" and p.evidence_turns]
    spread = Counter(
        third
        for probe in probes
        for third in {thirds[turn] for turn in probe.evidence_turns if turn in thirds}
    )
    if any(spread[third] < MIN_PER_THIRD for third in range(3)):
        counts = [spread[third] for third in range(3)]
        issues.append(("evidence-spread", f"probes per third {counts}, need {MIN_PER_THIRD} each"))

    if not any(_in_noisy_output_only(scenario, probe) for probe in probes):
        issues.append(("noisy-only", "no fact appears only inside noisy tool output"))

    content = {turn.id: turn.content.casefold() for turn in scenario.script}
    passing = [
        probe
        for probe in probes
        if not any(CUE_WORDS.search(content.get(turn, "")) for turn in probe.evidence_turns)
    ]
    if len(passing) < MIN_IN_PASSING:
        issues.append(("in-passing", f"need {MIN_IN_PASSING} facts stated without a cue word"))
    return issues


def lint_scenario(scenario: Scenario) -> list[Issue]:
    rendered = render(scenario)
    found = [
        *_lint_probe_set(scenario),
        *_lint_probes(scenario),
        *_lint_noise(scenario, rendered),
        *_lint_placement(scenario, rendered),
    ]
    return [Issue(scenario.id, rule, message) for rule, message in found]


def _lint_shape(dataset: list[tuple[str, Scenario]]) -> list[Issue]:
    issues: list[str] = []
    splits = Counter(split for split, _ in dataset)
    if dict(splits) != SPLITS:
        issues.append(f"need {SPLITS} scenarios, found {dict(splits)}")
    ids = [scenario.id for _, scenario in dataset]
    if len(set(ids)) != len(ids):
        issues.append("duplicate scenario id")
    domains = [scenario.domain for _, scenario in dataset]
    if sorted(domains) != sorted(DOMAINS):
        issues.append(f"need each domain once: {', '.join(DOMAINS)}")
    if sum(domain in NON_CODING_DOMAINS for domain in domains) < MIN_NON_CODING:
        issues.append(f"need at least {MIN_NON_CODING} domains that are not about coding")
    return [Issue("dataset", "dataset-shape", message) for message in issues]


def lint_dataset(dataset: list[tuple[str, Scenario]]) -> list[Issue]:
    issues = _lint_shape(dataset)
    for _, scenario in dataset:
        issues += lint_scenario(scenario)
    return issues


# Freezing


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def current_hashes(bench_dir: Path) -> dict[str, dict[str, str]]:
    """Hashes of every scenario file and its rendered text, keyed `split/id`."""
    hashes: dict[str, dict[str, str]] = {}
    for split, path in scenario_paths(bench_dir):
        rendered = render(load_scenario(path))
        hashes[f"{split}/{path.stem}"] = {
            "file_sha256": _sha256(path.read_bytes()),
            "rendered_sha256": _sha256(rendered.text().encode("utf-8")),
        }
    return hashes


def read_frozen(bench_dir: Path) -> dict[str, Any]:
    path = bench_dir / FROZEN_NAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        _need(isinstance(data["scenarios"], dict), "no scenarios")
        _need(isinstance(data["dataset_version"], int), "no dataset_version")
    except (OSError, ValueError, KeyError, TypeError, DatasetError) as error:
        raise DatasetError(f"cannot read {path}: {error}") from error
    return dict(data)


def _frozen_text(data: Mapping[str, Any]) -> str:
    return json.dumps(data, indent=2) + "\n"


def frozen_sha256(bench_dir: Path) -> str:
    """The hash that names the synthetic data: of `FROZEN.json` without its other sections.

    It is the hash of the whole file as it was before the `sessions` section was added.
    """
    frozen = read_frozen(bench_dir)
    ours = {key: frozen[key] for key in ("dataset_version", "scenarios")}
    return _sha256(_frozen_text(ours).encode("utf-8"))


def frozen_mismatches(bench_dir: Path) -> list[str]:
    """What differs between the files on disk and `FROZEN.json`; empty if nothing does."""
    frozen = read_frozen(bench_dir)
    now = current_hashes(bench_dir)
    then = frozen["scenarios"]
    problems = []
    if frozen["dataset_version"] != DATASET_VERSION:
        problems.append(f"dataset_version is {frozen['dataset_version']}, code {DATASET_VERSION}")
    for key in sorted(set(then) | set(now)):
        if key not in now:
            problems.append(f"{key}: missing")
        elif key not in then:
            problems.append(f"{key}: not frozen")
        elif then[key] != now[key]:
            problems.append(f"{key}: changed")
    return problems


def freeze(bench_dir: Path) -> Path:
    """Write `FROZEN.json`. Refuses a lint failure, and a change without a version bump."""
    issues = lint_dataset(load_dataset(bench_dir))
    _need(not issues, f"lint found {len(issues)} issues; run `ctxlayer bench lint`")
    path = bench_dir / FROZEN_NAME
    hashes = current_hashes(bench_dir)
    others: dict[str, Any] = {}
    if path.exists():
        frozen = read_frozen(bench_dir)
        others = {key: frozen[key] for key in frozen if key not in ("dataset_version", "scenarios")}
        _need(
            frozen["scenarios"] == hashes or frozen["dataset_version"] != DATASET_VERSION,
            "frozen data changed; bump DATASET_VERSION and re-run every condition",
        )
    data = {"dataset_version": DATASET_VERSION, "scenarios": hashes, **others}
    path.write_text(_frozen_text(data), encoding="utf-8")
    return path
