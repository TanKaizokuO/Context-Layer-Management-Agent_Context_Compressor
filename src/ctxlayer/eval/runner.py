"""Plan and run the benchmark: one call per (transcript, condition), one row per answer.

Every model call goes through cassettes, so a stopped run resumes without paying twice. The rows
of a run hold nothing that differs between a live run and its replay: no time, run id or commit.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ctxlayer import __version__
from ctxlayer.compressors import base
from ctxlayer.errors import CallBudgetExceeded, CtxError, DatasetError
from ctxlayer.eval import answer, dataset, report
from ctxlayer.eval.score import score
from ctxlayer.providers.base import DEFAULT_MODEL, ModelProvider, ModelRequest, ModelResponse
from ctxlayer.providers.budget import CallBudget
from ctxlayer.providers.replay import ReplayProvider
from ctxlayer.tokens import TokenCounter
from ctxlayer.types import Budget, Transcript, Usage

PROVIDERS = ("fake", "replay", "claude-code")
FULL = "full"
NONE = "none"
OVERRUN_PERCENT = 5  # a packet further over its target than this is cut at the target
_PROMPT_DIR = Path(__file__).resolve().parents[1] / "prompts"

Echo = Callable[[str], None]


@dataclass(frozen=True)
class RunConfig:
    split: str
    compressors: tuple[str, ...]
    budgets: tuple[float, ...]  # fractions of the source tokens
    provider: str
    model: str = DEFAULT_MODEL
    seed: int = base.DEFAULT_SEED

    def __post_init__(self) -> None:
        if self.split not in dataset.SPLITS:
            raise CtxError(f"unknown split: {self.split!r}")
        if self.provider not in PROVIDERS:
            raise CtxError(f"unknown provider: {self.provider!r}")
        for name in self.compressors:
            base.spec_for(name)
        if not self.compressors or len(set(self.compressors)) != len(self.compressors):
            raise CtxError("give at least one compressor, each once")
        if not self.budgets or len(set(self.budgets)) != len(self.budgets):
            raise CtxError("give at least one budget, each once")
        if not all(0 < budget < 1 for budget in self.budgets):
            raise CtxError(f"a budget is a fraction of the source, between 0 and 1: {self.budgets}")


@dataclass(frozen=True)
class Condition:
    name: str
    compressor: str | None = None  # None for `full` and `none`
    budget: float | None = None


@dataclass(frozen=True)
class Item:
    transcript: Transcript
    probes: tuple[dataset.Probe, ...]


@dataclass(frozen=True)
class Plan:
    config: RunConfig
    items: tuple[Item, ...]
    conditions: tuple[Condition, ...]
    compression_calls: int
    dataset_version: int
    dataset_sha256: str

    @property
    def answer_calls(self) -> int:
        return len(self.items) * len(self.conditions)

    @property
    def expected_calls(self) -> int:
        return self.answer_calls + self.compression_calls

    @property
    def rows(self) -> int:
        return len(self.conditions) * sum(len(item.probes) for item in self.items)

    def describe(self) -> list[str]:
        names = ", ".join(condition.name for condition in self.conditions)
        live = self.expected_calls if self.config.provider == "claude-code" else 0
        return [
            f"plan: {self.config.split} split, {len(self.items)} transcripts x "
            f"{len(self.conditions)} conditions ({names})",
            f"expected model calls: {self.expected_calls} "
            f"({self.answer_calls} answer + {self.compression_calls} compression)",
            f"expected live calls: {live} (provider {self.config.provider})",
        ]


@dataclass(frozen=True)
class RunResult:
    run_dir: Path
    calls: int
    """Model calls this invocation made. Cassette hits are not calls."""


def build_plan(config: RunConfig, bench_dir: Path, counter: TokenCounter) -> Plan:
    problems = dataset.frozen_mismatches(bench_dir)
    if problems:
        raise DatasetError(f"benchmark data differs from FROZEN.json: {'; '.join(problems)}")
    items = []
    for split, scenario in dataset.load_dataset(bench_dir):
        if split == config.split:
            items.append(Item(dataset.render(scenario).transcript, scenario.probes))
    if not items:
        raise DatasetError(f"no scenarios in the {config.split} split")
    conditions = [Condition(FULL), Condition(NONE)]
    conditions += [
        Condition(f"{name}@{budget:g}", name, budget)
        for name in config.compressors
        for budget in config.budgets
    ]
    calls = sum(
        base.spec_for(name).calls(item.transcript, counter) * len(config.budgets)
        for name in config.compressors
        for item in items
    )
    frozen = (bench_dir / dataset.FROZEN_NAME).read_bytes()
    return Plan(
        config=config,
        items=tuple(items),
        conditions=tuple(conditions),
        compression_calls=calls,
        dataset_version=dataset.DATASET_VERSION,
        dataset_sha256=hashlib.sha256(frozen).hexdigest(),
    )


# The offline answerer


def _look_up(probe: dataset.Probe, context: str) -> str | None:
    """The gold answer if the context holds it, else None."""
    if probe.scorer is None:
        return None
    if probe.scorer == "keywords":
        found = [
            next((alias for alias in group if dataset.contains(context, alias)), None)
            for group in probe.gold["all_of"]
        ]
        return None if None in found else "; ".join(alias for alias in found if alias)
    return next((alias for alias in probe.aliases() if dataset.contains(context, alias)), None)


def lookup_answerer(plan: Plan) -> Callable[[ModelRequest], Mapping[str, Any]]:
    """A handler for `FakeProvider`: it knows the gold values and reports those in its context.

    It exercises the pipeline offline. What it scores says nothing about any model.
    """
    probes = {item.transcript.id: item.probes for item in plan.items}

    def reply(request: ModelRequest) -> Mapping[str, Any]:
        transcript_id = request.tag.split(":")[1]
        context = request.prompt.partition("<context>\n")[2].rpartition("\n</context>")[0]
        if context == answer.NO_CONTEXT:
            context = ""
        answers = []
        for probe in probes[transcript_id]:
            value = _look_up(probe, context)
            answers.append({"id": probe.id, "found": value is not None, "answer": value or ""})
        return {"answers": answers}

    return reply


# Running


class _Counted:
    """Count the calls that get past the cassettes."""

    def __init__(self, provider: ModelProvider) -> None:
        self.provider = provider
        self.calls = 0

    @property
    def name(self) -> str:
        return self.provider.name

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.calls += 1
        return self.provider.complete(request)


class _Seen:
    """Note who produced each reply, so a fake one can never pass as a result."""

    def __init__(self, provider: ModelProvider) -> None:
        self.provider = provider
        self.providers: set[str] = set()

    @property
    def name(self) -> str:
        return self.provider.name

    def complete(self, request: ModelRequest) -> ModelResponse:
        response = self.provider.complete(request)
        self.providers.add(response.provider)
        return response


def git_commit(directory: Path) -> str | None:
    """HEAD, with `-dirty` if tracked files differ from it. None outside a repository."""

    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", *args], cwd=directory, capture_output=True, text=True, check=True, timeout=30
        )
        return done.stdout.strip()

    try:
        head = git("rev-parse", "HEAD")
        dirty = git("status", "--porcelain", "--untracked-files=no")
    except (OSError, subprocess.SubprocessError):
        return None
    return f"{head}-dirty" if dirty else head


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def prompt_hashes() -> dict[str, str]:
    hashes = {
        "answer.system": _sha256(answer.SYSTEM),
        "answer.schema": _sha256(json.dumps(answer.SCHEMA, sort_keys=True)),
    }
    for path in sorted(_PROMPT_DIR.glob("*.md")):
        hashes[f"prompts/{path.name}"] = _sha256(path.read_text(encoding="utf-8"))
    return hashes


def _config_record(plan: Plan, counter: TokenCounter) -> dict[str, Any]:
    """Everything that must match for one run to continue another."""
    config = asdict(plan.config)
    return {
        **config,
        "compressors": list(plan.config.compressors),
        "budgets": list(plan.config.budgets),
        "counter": type(counter).__name__,
        "dataset_version": plan.dataset_version,
        "dataset_sha256": plan.dataset_sha256,
        "prompts_sha256": prompt_hashes(),
    }


def _write_json(path: Path, data: Mapping[str, Any]) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _check_resume(path: Path, record: Mapping[str, Any]) -> bool:
    """True if this continues an earlier run. Refuses to continue a different one."""
    if not path.exists():
        return False
    try:
        earlier = json.loads(path.read_text(encoding="utf-8"))["config"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CtxError(f"cannot read {path}: {error}") from error
    if earlier != record:
        changed = sorted(k for k in set(record) | set(earlier) if record.get(k) != earlier.get(k))
        raise CtxError(f"{path.parent} holds a run with other {', '.join(changed)}; use --run-id")
    return True


def _rows(
    plan: Plan,
    item: Item,
    condition: Condition,
    compressors: Mapping[str, base.Compressor],
    provider: _Seen,
    counter: TokenCounter,
) -> list[dict[str, Any]]:
    """Compress if the condition asks for it, ask once, and score every probe."""
    provider.providers = set()
    source = item.transcript.render()
    source_tokens = counter.count(source)
    target: int | None = None
    context: str | None = None
    compression = Usage()
    over_budget = passthrough = False
    warnings: tuple[str, ...] = ()
    if condition.name == FULL:
        context = source
    elif condition.compressor is not None and condition.budget is not None:
        target = max(1, int(source_tokens * condition.budget))
        # Benchmark runs pass no pins (docs/metric.md, section 3.6).
        result = compressors[condition.compressor].compress(item.transcript, Budget(target))
        context, compression, warnings = result.text, result.usage, result.warnings
        passthrough = bool(result.meta.get("passthrough", False))
        over_budget = counter.count(context) * 100 > target * (100 + OVERRUN_PERCENT)
        if over_budget:
            context = counter.truncate_to(context, target)

    answers = answer.answer_probes(
        provider,
        item.transcript.id,
        condition.name,
        context,
        item.probes,
        model=plan.config.model,
    )
    shared = {
        "split": plan.config.split,
        "transcript_id": item.transcript.id,
        "condition": condition.name,
        "compressor": condition.compressor,
        "budget": condition.budget,
        "planned_rows": plan.rows,
        "source_tokens": source_tokens,
        "target_tokens": target,
        "context_tokens": 0 if context is None else counter.count(context),
        "over_budget": over_budget,
        "passthrough": passthrough,
        "warnings": list(warnings),
        "model": answers.model,
        "providers": sorted(provider.providers),
        "answer_provider": answers.provider,
        # One call answers all probes: its usage repeats on each of its rows.
        "answer_usage": answers.usage.to_dict(),
        "compress_usage": compression.to_dict(),
    }
    rows = []
    for probe in item.probes:
        given = answers.answers[probe.id]
        rows.append(
            {
                **shared,
                "probe_id": probe.id,
                "category": probe.category,
                "outcome": score(probe, given).value,
                "found": None if given is None else given.found,
                "answer": None if given is None else given.answer,
            }
        )
    return rows


def run(
    plan: Plan,
    *,
    inner: ModelProvider | None,
    counter: TokenCounter,
    bench_dir: Path,
    echo: Echo,
    results_dir: Path | None = None,
    max_calls: int | None = None,
    run_id: str | None = None,
    cassette_dir: Path | None = None,
    cli_version: str | None = None,
) -> RunResult:
    """Run `plan`, or continue it. `inner` makes the calls; None means cassettes only.

    Any provider but the fake is live: it needs `max_calls`, and the run does not start if the
    plan expects more calls than that.
    """
    if (inner is None) != (plan.config.provider == "replay"):
        raise CtxError(f"provider {plan.config.provider} does not match the one given")
    for line in plan.describe():
        echo(line)
    live = inner is not None and inner.name != "fake"
    if live:
        if max_calls is None:
            raise CtxError("a live run needs --max-calls")
        if plan.expected_calls > max_calls:
            raise CallBudgetExceeded(
                f"the plan expects {plan.expected_calls} model calls; --max-calls is {max_calls}. "
                "Nothing was called"
            )

    record = _config_record(plan, counter)
    if run_id is None:
        digest = _sha256(json.dumps(record, sort_keys=True))[:8]
        run_id = f"{plan.config.split}-{plan.config.provider}-{digest}"
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]*", run_id):
        raise CtxError(f"a run id is a plain name: {run_id!r}")
    run_dir = (results_dir or bench_dir / "results") / run_id
    manifest_path = run_dir / "manifest.json"
    resumed = _check_resume(manifest_path, record)

    shared_cassettes = bench_dir / "cassettes"
    if cassette_dir is None:
        fake = inner is not None and not live
        cassette_dir = run_dir / "cassettes" if fake else shared_cassettes
    if inner is not None and not live and cassette_dir.resolve() == shared_cassettes.resolve():
        # A fake reply has the key of a live one, so a live run would take it for its own.
        raise CtxError(f"fake replies must not go into {shared_cassettes}")

    counted: _Counted | None = None
    capped: CallBudget | None = None
    if inner is not None:
        if live:
            assert max_calls is not None  # checked above
            capped = CallBudget(inner, max_calls)
        counted = _Counted(capped or inner)
    provider = _Seen(ReplayProvider(cassette_dir, inner=counted))
    resources = base.Resources(counter, provider, plan.config.model, plan.config.seed)
    compressors = {name: base.spec_for(name).factory(resources) for name in plan.config.compressors}

    commit = git_commit(bench_dir)
    manifest = {
        "run_id": run_id,
        "complete": False,
        "config": record,
        "models": {"answerer": plan.config.model, "compressor": plan.config.model},
        "expected_calls": plan.expected_calls,
        "planned_rows": plan.rows,
        "ctxlayer_version": __version__,
        "cli_version": cli_version,
        "git_commit": commit,
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    _write_json(manifest_path, manifest)
    if live and plan.config.split == "test":
        entry = {
            "run_id": run_id,
            "started": datetime.now(UTC).isoformat(timespec="seconds"),
            "resumed": resumed,
            "git_commit": commit,
            "dataset_sha256": plan.dataset_sha256,
        }
        with (bench_dir / report.TEST_RUNS_NAME).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry) + "\n")

    complete = False
    try:
        with (run_dir / report.ROWS_NAME).open("w", encoding="utf-8") as stream:
            for item in plan.items:
                for condition in plan.conditions:
                    rows = _rows(plan, item, condition, compressors, provider, counter)
                    for row in rows:
                        stream.write(json.dumps(row) + "\n")
                    stream.flush()
                    correct = sum(row["outcome"] == "correct" for row in rows)
                    echo(f"{item.transcript.id} {condition.name}: {correct}/{len(rows)} correct")
        complete = True
    finally:
        calls = 0 if counted is None else (capped.calls if capped else counted.calls)
        if not complete:
            echo(f"stopped after {calls} model calls; run the same command again to resume")
    _write_json(manifest_path, {**manifest, "complete": True})
    return RunResult(run_dir, calls)
