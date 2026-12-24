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
from ctxlayer.eval import answer, dataset, judge, longmemeval, report
from ctxlayer.eval.score import Outcome, score
from ctxlayer.providers.base import (
    DEFAULT_JUDGE_MODEL,
    DEFAULT_MODEL,
    ModelProvider,
    ModelRequest,
    ModelResponse,
)
from ctxlayer.providers.budget import CallBudget
from ctxlayer.providers.replay import ReplayProvider
from ctxlayer.tokens import TokenCounter
from ctxlayer.types import Budget, Transcript, Usage

PROVIDERS = ("fake", "replay", "claude-code", "anthropic")
SPLITS = (*dataset.SPLITS, longmemeval.SPLIT)
FULL = "full"
NONE = "none"
OVERRUN_PERCENT = 5  # a packet further over its target than this is cut at the target
JUDGED = "judge"  # the scorer of a probe whose gold answer is free text
# LongMemEval replies quote the dataset, so theirs is a separate directory that git ignores.
CASSETTES = "cassettes"
LONGMEMEVAL_CASSETTES = "cassettes-longmemeval"
# The judge does not tell a stale value from a wrong one. Both count as corruption.
_LABEL_OUTCOMES = {
    "correct": Outcome.CORRECT,
    "stale_or_wrong": Outcome.WRONG,
    "declined": Outcome.LOST,
}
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
        if self.split not in SPLITS:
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
    dataset_version: int | str
    dataset_sha256: str

    @property
    def judged(self) -> bool:
        return self.config.split == longmemeval.SPLIT

    @property
    def answer_calls(self) -> int:
        return len(self.items) * len(self.conditions)

    @property
    def judge_calls(self) -> int:
        return judge.calls_needed(self.rows) if self.judged else 0

    @property
    def expected_calls(self) -> int:
        return self.answer_calls + self.compression_calls + self.judge_calls

    @property
    def rows(self) -> int:
        return len(self.conditions) * sum(len(item.probes) for item in self.items)

    def describe(self) -> list[str]:
        names = ", ".join(condition.name for condition in self.conditions)
        live = 0 if self.config.provider in ("fake", "replay") else self.expected_calls
        judging = f" + {self.judge_calls} judge" if self.judged else ""
        return [
            f"plan: {self.config.split} split, {len(self.items)} transcripts x "
            f"{len(self.conditions)} conditions ({names})",
            f"expected model calls: {self.expected_calls} "
            f"({self.answer_calls} answer + {self.compression_calls} compression{judging})",
            f"expected live calls: {live} (provider {self.config.provider})",
        ]


@dataclass(frozen=True)
class RunResult:
    run_dir: Path
    calls: int
    """Model calls this invocation made. Cassette hits are not calls."""


def _synthetic_items(split: str, bench_dir: Path) -> list[Item]:
    problems = dataset.frozen_mismatches(bench_dir)
    if problems:
        raise DatasetError(f"benchmark data differs from FROZEN.json: {'; '.join(problems)}")
    items = [
        Item(dataset.render(scenario).transcript, scenario.probes)
        for found, scenario in dataset.load_dataset(bench_dir)
        if found == split
    ]
    if not items:
        raise DatasetError(f"no scenarios in the {split} split")
    return items


def _longmemeval_items(bench_dir: Path, cache_dir: Path) -> list[Item]:
    """One transcript with one probe per question. The question type is the category."""
    return [
        Item(
            question.transcript,
            (dataset.Probe("q1", question.type, question.question, JUDGED, question.gold, (), ()),),
        )
        for question in longmemeval.load_subset(cache_dir, bench_dir)
    ]


def build_plan(
    config: RunConfig,
    bench_dir: Path,
    counter: TokenCounter,
    cache_dir: Path = longmemeval.CACHE_DIR,
) -> Plan:
    """`cache_dir` holds the LongMemEval download; the other splits do not use it."""
    version: int | str
    if config.split == longmemeval.SPLIT:
        items = _longmemeval_items(bench_dir, cache_dir)
        version, sha256 = longmemeval.REVISION, longmemeval.SHA256
    else:
        items = _synthetic_items(config.split, bench_dir)
        version = dataset.DATASET_VERSION
        sha256 = hashlib.sha256((bench_dir / dataset.FROZEN_NAME).read_bytes()).hexdigest()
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
    return Plan(
        config=config,
        items=tuple(items),
        conditions=tuple(conditions),
        compression_calls=calls,
        dataset_version=version,
        dataset_sha256=sha256,
    )


# The offline model


def _look_up(probe: dataset.Probe, context: str) -> str | None:
    """The gold answer if the context holds it, else None."""
    if probe.scorer is None:
        return None
    if probe.scorer == JUDGED:
        return str(probe.gold) if dataset.contains(context, probe.gold) else None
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


def _offline_labels(request: ModelRequest) -> Mapping[str, Any]:
    """Label the pairs of one judge call by looking for the gold answer in the candidate."""
    body = request.prompt.partition("<pairs>\n")[2].partition("\n</pairs>")[0]
    labels = []
    for line in body.split("\n"):
        pair = json.loads(line)
        if not pair["candidate"]:
            label = "declined"
        elif dataset.contains(pair["candidate"], pair["gold"]):
            label = "correct"
        else:
            label = "stale_or_wrong"
        labels.append({"id": pair["id"], "label": label})
    return {"labels": labels}


def offline_model(plan: Plan) -> Callable[[ModelRequest], str | Mapping[str, Any]]:
    """A handler for `FakeProvider` that replies to every kind of request a run makes.

    Its summary holds no fact and its ledger is empty: only the plumbing is exercised.
    """
    answerer = lookup_answerer(plan)

    def reply(request: ModelRequest) -> str | Mapping[str, Any]:
        kind = request.tag.partition(":")[0]
        if kind == "answer":
            return answerer(request)
        if kind == "judge":
            return _offline_labels(request)
        if kind == "ledger":
            return {"facts": []}
        if kind == "summary":
            return "offline summary"
        raise CtxError(f"the fake provider has no reply for {request.tag!r}")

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
    judging = (
        {
            "judge": {
                "model": DEFAULT_JUDGE_MODEL,
                "prompt_sha256": judge.prompt_sha256(),
                "pairs_per_call": judge.BATCH_SIZE,
            }
        }
        if plan.judged
        else {}
    )
    return {
        **asdict(plan.config),
        "compressors": list(plan.config.compressors),
        "budgets": list(plan.config.budgets),
        "counter": type(counter).__name__,
        "dataset_version": plan.dataset_version,
        "dataset_sha256": plan.dataset_sha256,
        "prompts_sha256": prompt_hashes(),
        **judging,
    }


def _write_json(path: Path, data: Mapping[str, Any]) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _check_same_settings(path: Path, record: Mapping[str, Any]) -> None:
    """Refuse to write into the directory of a run with other settings."""
    if not path.exists():
        return
    try:
        earlier = json.loads(path.read_text(encoding="utf-8"))["config"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CtxError(f"cannot read {path}: {error}") from error
    if earlier != record:
        changed = sorted(k for k in set(record) | set(earlier) if record.get(k) != earlier.get(k))
        raise CtxError(f"{path.parent} holds a run with other {', '.join(changed)}; use --run-id")


def _start_event(
    bench_dir: Path, split: str, run_id: str, rerun_reason: str | None
) -> dict[str, Any]:
    """How this start goes into the log of runs on held-out data.

    One run is one set of answers. Going on after a stop replays the recorded answers and asks
    only for the missing ones, so it is a `resume` of the same run. Anything else is a further
    look at held-out data: a new `start`, which needs a reason if the split has been run before.
    """
    earlier = [entry for entry in report.read_test_runs(bench_dir) if entry["split"] == split]
    mine = [entry["event"] for entry in earlier if entry["run_id"] == run_id]
    if mine and mine[-1] != "complete":
        return {"event": "resume"}
    if not earlier:
        return {"event": "start"}
    if not rerun_reason:
        raise CtxError(
            f"the {split} split has already been run; rebuild its report with --provider replay, "
            "or give --rerun-reason to run it again. Nothing was called"
        )
    return {"event": "start", "reason": rerun_reason}


def _log_run(bench_dir: Path, entry: Mapping[str, Any]) -> None:
    stamped = {"at": datetime.now(UTC).isoformat(timespec="seconds"), **entry}
    with (bench_dir / report.TEST_RUNS_NAME).open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(stamped) + "\n")


def _rows(
    plan: Plan,
    item: Item,
    condition: Condition,
    compressors: Mapping[str, base.Compressor],
    provider: _Seen,
    counter: TokenCounter,
) -> list[dict[str, Any]]:
    """Compress if the condition asks for it, ask once, and score every probe.

    A judged probe gets no outcome here: `_judge_rows` adds it once all answers are in.
    """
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
                "outcome": None if probe.scorer == JUDGED else score(probe, given).value,
                "found": None if given is None else given.found,
                "answer": None if given is None else given.answer,
            }
        )
    return rows


def _judge_rows(
    plan: Plan,
    rows: list[dict[str, Any]],
    provider: _Seen,
    calibration_path: Path,
    agreement: tuple[int, int],
) -> list[dict[str, Any]]:
    """`rows` with the judge's labels and the outcomes that follow from them."""
    probes = {(item.transcript.id, probe.id): probe for item in plan.items for probe in item.probes}
    candidates = [row["answer"] if row["found"] else "" for row in rows]
    pairs = []
    for number, (row, candidate) in enumerate(zip(rows, candidates, strict=True)):
        probe = probes[row["transcript_id"], row["probe_id"]]
        pairs.append(judge.Pair(str(number), probe.question, probe.gold, candidate))
    provider.providers = set()
    labels = judge.score_pairs(provider, pairs, calibration_path, model=DEFAULT_JUDGE_MODEL)

    judged = []
    for pair, row in zip(pairs, rows, strict=True):
        label = labels[pair.id]
        # Not found, or found with no answer, is lost by definition (docs/metric.md, 3.3).
        outcome = _LABEL_OUTCOMES[label] if pair.candidate.strip() else Outcome.LOST
        found = {
            **row,
            "outcome": outcome.value,
            "providers": sorted(provider.providers | set(row["providers"])),
            "judge": {
                "model": DEFAULT_JUDGE_MODEL,
                "matched": agreement[0],
                "total": agreement[1],
            },
            "judge_label": label,
        }
        del found["warnings"]  # they can hold model text about the source, and rows are published
        judged.append(found)
    return judged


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
    rerun_reason: str | None = None,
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
    calibration_path = bench_dir / judge.CALIBRATION_NAME
    agreement = (0, 0)
    if plan.judged:  # before any call: without a calibrated judge the answers cannot be scored
        agreement = judge.require_calibrated(calibration_path, DEFAULT_JUDGE_MODEL)

    record = _config_record(plan, counter)
    if run_id is None:
        digest = _sha256(json.dumps(record, sort_keys=True))[:8]
        run_id = f"{plan.config.split}-{plan.config.provider}-{digest}"
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]*", run_id):
        raise CtxError(f"a run id is a plain name: {run_id!r}")
    run_dir = (results_dir or bench_dir / "results") / run_id
    manifest_path = run_dir / "manifest.json"
    _check_same_settings(manifest_path, record)

    committed = bench_dir / CASSETTES
    private = bench_dir / LONGMEMEVAL_CASSETTES
    if cassette_dir is None:
        fake = inner is not None and not live
        shared = private if plan.judged else committed
        cassette_dir = run_dir / CASSETTES if fake else shared
    chosen = cassette_dir.resolve()
    if inner is not None and not live and chosen in (committed.resolve(), private.resolve()):
        # A fake reply has the key of a live one, so a live run would take it for its own.
        raise CtxError(f"fake replies must not go into {cassette_dir}")
    if plan.judged and chosen == committed.resolve():
        raise CtxError(f"LongMemEval replies must not go into {committed}, which is committed")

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
    logged: dict[str, Any] | None = None
    start: dict[str, Any] = {}
    if live and plan.config.split in report.PUBLISHED:
        logged = {"run_id": run_id, "split": plan.config.split}
        start = _start_event(bench_dir, plan.config.split, run_id, rerun_reason)
    manifest = {
        "run_id": run_id,
        "complete": False,
        "config": record,
        "models": {
            "answerer": plan.config.model,
            "compressor": plan.config.model,
            **({"judge": DEFAULT_JUDGE_MODEL} if plan.judged else {}),
        },
        "expected_calls": plan.expected_calls,
        "planned_rows": plan.rows,
        "ctxlayer_version": __version__,
        "cli_version": cli_version,
        "git_commit": commit,
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    _write_json(manifest_path, manifest)
    if logged is not None:
        origin = {
            "git_commit": commit,
            "dataset_sha256": plan.dataset_sha256,
            "compressors": list(plan.config.compressors),
        }
        _log_run(bench_dir, {**logged, **start, **origin})

    def calls_made() -> int:
        return 0 if counted is None else (capped.calls if capped else counted.calls)

    try:
        with (run_dir / report.ROWS_NAME).open("w", encoding="utf-8") as stream:
            unjudged: list[dict[str, Any]] = []
            for item in plan.items:
                for condition in plan.conditions:
                    rows = _rows(plan, item, condition, compressors, provider, counter)
                    if plan.judged:
                        unjudged += rows
                        echo(f"{item.transcript.id} {condition.name}: answered")
                        continue
                    for row in rows:
                        stream.write(json.dumps(row) + "\n")
                    stream.flush()
                    correct = sum(row["outcome"] == "correct" for row in rows)
                    echo(f"{item.transcript.id} {condition.name}: {correct}/{len(rows)} correct")
            if plan.judged:
                for row in _judge_rows(plan, unjudged, provider, calibration_path, agreement):
                    stream.write(json.dumps(row) + "\n")
                echo(f"judged {len(unjudged)} answers")
    except BaseException as error:
        echo(f"stopped after {calls_made()} model calls; run the same command again to resume")
        if logged is not None:
            cause = type(error).__name__
            _log_run(bench_dir, {**logged, "event": "stop", "calls": calls_made(), "cause": cause})
        raise
    _write_json(manifest_path, {**manifest, "complete": True})
    if logged is not None:
        _log_run(bench_dir, {**logged, "event": "complete", "calls": calls_made()})
    return RunResult(run_dir, calls_made())
