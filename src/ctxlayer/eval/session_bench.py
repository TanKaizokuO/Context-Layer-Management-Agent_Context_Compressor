"""The cross-session evaluation: a loaded ledger against session 2 alone.

For each scenario of `eval/session_data.py`, in this order:

1. extract facts from session 1 and save those that pass into a session in a temporary store;
2. extract facts from session 2, showing the stored facts so it can supersede them, and save;
3. ask every probe with the loaded ledger as context;
4. ask every probe with the text of session 2 as context.

Both answer calls use the answerer of the tier 1 benchmark, with the same system prompt, schema,
questions, model and token budget. There are no `full` and `none` controls, so no probe is left
out as ineligible: the report counts outcomes by probe type and does not call them recall.
"""

from __future__ import annotations

import json
import re
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ctxlayer.errors import CallBudgetExceeded, CtxError, DatasetError
from ctxlayer.eval import answer, dataset, report, runner, session_data
from ctxlayer.eval.score import Outcome, score
from ctxlayer.ledger.extract import Extraction, chunks, extract
from ctxlayer.memory.sessions import Saved, Sessions
from ctxlayer.memory.store import MemoryStore
from ctxlayer.providers.base import DEFAULT_MODEL, ModelProvider, ModelRequest
from ctxlayer.providers.budget import CallBudget
from ctxlayer.providers.replay import ReplayProvider
from ctxlayer.tokens import TokenCounter
from ctxlayer.types import Budget

SPLIT = "sessions"  # its name in the log of live runs
LOADED = "loaded_ledger"
ALONE = "session2_only"
CONDITIONS = (LOADED, ALONE)
PACKET_SUFFIX = ".packet.txt"
_TYPE_NAMES = {
    "session1": "Stated only in session 1",
    "changed": "Changed in session 2",
    "session2": "Stated only in session 2",
    "abstain": "Never stated",
}


@dataclass(frozen=True)
class SessionPlan:
    scenarios: tuple[session_data.SessionScenario, ...]
    provider: str
    model: str
    extraction_calls: int
    dataset_sha256: str

    @property
    def answer_calls(self) -> int:
        return len(self.scenarios) * len(CONDITIONS)

    @property
    def expected_calls(self) -> int:
        return self.extraction_calls + self.answer_calls

    def describe(self) -> list[str]:
        live = 0 if self.provider in ("fake", "replay") else self.expected_calls
        probes = sum(len(scenario.probes) for scenario in self.scenarios)
        return [
            f"plan: {len(self.scenarios)} two-session scenarios, {probes} probes x "
            f"{len(CONDITIONS)} conditions ({', '.join(CONDITIONS)})",
            f"expected model calls: {self.expected_calls} ({self.extraction_calls} ledger "
            f"updates + {self.answer_calls} answers)",
            f"expected live calls: {live} (provider {self.provider})",
        ]


def build_plan(
    bench_dir: Path, counter: TokenCounter, provider: str, model: str = DEFAULT_MODEL
) -> SessionPlan:
    if provider not in runner.PROVIDERS:
        raise CtxError(f"unknown provider: {provider!r}")
    scenarios = tuple(session_data.load_scenarios(bench_dir))
    problems = session_data.frozen_mismatches(bench_dir)
    if problems:
        raise DatasetError(f"session data differs from FROZEN.json: {'; '.join(problems)}")
    calls = sum(
        len(chunks(rendered.transcript, counter))
        for scenario in scenarios
        for rendered in scenario.sessions
    )
    return SessionPlan(scenarios, provider, model, calls, session_data.frozen_sha256(bench_dir))


# The offline model


def scripted_model(plan: SessionPlan) -> Any:
    """A handler for `FakeProvider`. It reads the script and the gold values: not a result.

    As extractor it proposes each sentence of the script as one fact, and supersedes the known
    facts that hold an old value of a change the sentence states. As answerer it reports the gold
    values it finds in its context.
    """
    scripts = {
        rendered.transcript.id: (scenario, script, rendered)
        for scenario in plan.scenarios
        for script, rendered in zip(scenario.scripts, scenario.sessions, strict=True)
    }
    probes = {scenario.id: scenario.probes for scenario in plan.scenarios}

    def facts(request: ModelRequest) -> Mapping[str, Any]:
        scenario, script, rendered = scripts[request.tag.split(":")[1]]
        block = request.prompt.partition("<known_facts>\n")[2].partition("\n</known_facts>")[0]
        known = [json.loads(line) for line in block.split("\n") if line]
        changes = [probe for probe in scenario.probes if probe.category == "changed"]
        proposed = []
        sentences = [
            (turn.id, sentence)
            for turn in script.script
            for sentence in re.split(r"(?<=[.?!])\s+", turn.content)
        ]
        for turn_id, sentence in sentences:
            older = [
                fact["id"]
                for fact in known
                for probe in changes
                if any(dataset.contains(sentence, alias) for alias in probe.aliases())
                and any(dataset.contains(fact["text"], wrong) for wrong in probe.wrong_values)
            ]
            proposed.append(
                {
                    "kind": "other",
                    "text": " ".join(sentence.split()),
                    "source_turns": [rendered.turn_ids[turn_id]],
                    "quote": sentence,
                    "priority": 2,
                    "supersedes": sorted(set(older)),
                }
            )
        return {"facts": proposed}

    def answers(request: ModelRequest) -> Mapping[str, Any]:
        context = request.prompt.partition("<context>\n")[2].rpartition("\n</context>")[0]
        replies = []
        for probe in probes[request.tag.split(":")[1]]:
            found = [alias for alias in probe.aliases() if dataset.contains(context, alias)]
            if probe.scorer == "keywords":
                groups = [
                    next((alias for alias in group if dataset.contains(context, alias)), None)
                    for group in probe.gold["all_of"]
                ]
                value = None if None in groups else "; ".join(a for a in groups if a)
            else:
                value = found[0] if found else None
            replies.append({"id": probe.id, "found": value is not None, "answer": value or ""})
        return {"answers": replies}

    def reply(request: ModelRequest) -> Mapping[str, Any]:
        kind = request.tag.partition(":")[0]
        if kind == "ledger":
            return facts(request)
        if kind == "answer":
            return answers(request)
        raise CtxError(f"the fake provider has no reply for {request.tag!r}")

    return reply


# Running


def _ledger_record(extraction: Extraction, saved: Saved) -> dict[str, Any]:
    """Counts only: the facts themselves are in the packet and the cassettes."""
    return {
        "proposed": len(extraction.facts),
        "saved": saved.added,
        "not_saved": dict(sorted(Counter(item.reason for item in saved.dropped).items())),
        "superseded_stored_facts": saved.superseded,
        "usage": extraction.usage.to_dict(),
    }


def _contexts(
    scenario: session_data.SessionScenario,
    provider: ModelProvider,
    counter: TokenCounter,
    model: str,
) -> tuple[str, list[dict[str, Any]]]:
    """Run both ledger updates and load the session: the packet, and a record of each update."""
    records = []
    with tempfile.TemporaryDirectory(prefix="ctxlayer-sessions-") as directory:
        sessions = Sessions(MemoryStore(Path(directory)))
        for rendered in scenario.sessions:
            known = sessions.active(scenario.id)
            extraction = extract(rendered.transcript, provider, counter, model=model, known=known)
            saved = sessions.save(
                scenario.id, extraction.facts, rendered.transcript, extraction.supersedes
            )
            records.append(_ledger_record(extraction, saved))
        loaded = sessions.load(scenario.id, Budget(scenario.budget_tokens), counter=counter)
    return loaded.text, records


def _rows(
    plan: SessionPlan,
    scenario: session_data.SessionScenario,
    condition: str,
    context: str,
    provider: ModelProvider,
    counter: TokenCounter,
) -> list[dict[str, Any]]:
    """Ask once and score every probe. Both conditions get the same budget rule."""
    budget = scenario.budget_tokens
    over_budget = counter.count(context) * 100 > budget * (100 + runner.OVERRUN_PERCENT)
    if over_budget:
        context = counter.truncate_to(context, budget)
    answers = answer.answer_probes(
        provider, scenario.id, condition, context, scenario.probes, model=plan.model
    )
    shared = {
        "scenario_id": scenario.id,
        "condition": condition,
        "budget_tokens": budget,
        "context_tokens": counter.count(context),
        "over_budget": over_budget,
        "model": answers.model,
        "answer_provider": answers.provider,
        # One call answers all probes: its usage repeats on each of its rows.
        "answer_usage": answers.usage.to_dict(),
    }
    rows = []
    for probe in scenario.probes:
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


def _spent(bench_dir: Path, run_id: str) -> int:
    """Calls that earlier, stopped starts of this run made."""
    return sum(
        entry.get("calls", 0)
        for entry in report.read_test_runs(bench_dir)
        if entry["split"] == SPLIT and entry["run_id"] == run_id and entry["event"] == "stop"
    )


def run(
    plan: SessionPlan,
    *,
    inner: ModelProvider | None,
    counter: TokenCounter,
    bench_dir: Path,
    echo: runner.Echo,
    results_dir: Path | None = None,
    max_calls: int | None = None,
    run_id: str | None = None,
    cassette_dir: Path | None = None,
    cli_version: str | None = None,
    rerun_reason: str | None = None,
) -> runner.RunResult:
    """Run `plan`, or continue it. `inner` makes the calls; None means cassettes only.

    `max_calls` covers every start of the run together. The report is written even when the run
    stops early, and names what is missing.
    """
    if (inner is None) != (plan.provider == "replay"):
        raise CtxError(f"provider {plan.provider} does not match the one given")
    for line in plan.describe():
        echo(line)
    live = inner is not None and inner.name != "fake"
    run_id = run_id or f"sessions-{plan.provider}"
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]*", run_id):
        raise CtxError(f"a run id is a plain name: {run_id!r}")
    capped: CallBudget | None = None
    if live:
        assert inner is not None
        if max_calls is None:
            raise CtxError("a live run needs --max-calls")
        if plan.expected_calls > max_calls:
            raise CallBudgetExceeded(
                f"the plan expects {plan.expected_calls} model calls; --max-calls is {max_calls}. "
                "Nothing was called"
            )
        capped = CallBudget(inner, max(0, max_calls - _spent(bench_dir, run_id)))

    committed = bench_dir / runner.CASSETTES
    run_dir = (results_dir or bench_dir / "results") / run_id
    fake = inner is not None and not live
    if cassette_dir is None:
        cassette_dir = run_dir / runner.CASSETTES if fake else committed
    if fake and cassette_dir.resolve() == committed.resolve():
        # A fake reply has the key of a live one, so a live run would take it for its own.
        raise CtxError(f"fake replies must not go into {cassette_dir}")
    counted = None if inner is None else runner.Counted(capped or inner)
    provider = ReplayProvider(cassette_dir, inner=counted)

    start: dict[str, Any] = {}
    if live:
        start = runner.start_event(bench_dir, SPLIT, run_id, rerun_reason)
    record = {
        "model": plan.model,
        "provider": plan.provider,
        "counter": type(counter).__name__,
        "sessions_version": session_data.SESSIONS_VERSION,
        "dataset_sha256": plan.dataset_sha256,
        "prompts_sha256": runner.prompt_hashes(),
    }
    manifest = {
        "run_id": run_id,
        "complete": False,
        "config": record,
        "expected_calls": plan.expected_calls,
        "cli_version": cli_version,
        "git_commit": runner.git_commit(bench_dir),
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = run_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    logged = {"run_id": run_id, "split": SPLIT}
    if live:
        origin = {"git_commit": manifest["git_commit"], "dataset_sha256": plan.dataset_sha256}
        runner.log_run(bench_dir, {**logged, **start, **origin})

    def calls_made() -> int:
        if counted is None:
            return 0
        return capped.calls if capped else counted.calls

    rows: list[dict[str, Any]] = []
    try:
        for scenario in plan.scenarios:
            packet, records = _contexts(scenario, provider, counter, plan.model)
            (run_dir / f"{scenario.id}{PACKET_SUFFIX}").write_text(packet + "\n", encoding="utf-8")
            contexts = {LOADED: packet, ALONE: scenario.sessions[1].text()}
            for condition in CONDITIONS:
                found = _rows(plan, scenario, condition, contexts[condition], provider, counter)
                if condition == LOADED:
                    found = [{**row, "ledger": records} for row in found]
                rows += found
                correct = sum(row["outcome"] == "correct" for row in found)
                echo(f"{scenario.id} {condition}: {correct}/{len(found)} correct")
    except BaseException as error:
        echo(f"stopped after {calls_made()} model calls")
        if live:
            cause = type(error).__name__
            runner.log_run(
                bench_dir, {**logged, "event": "stop", "calls": calls_made(), "cause": cause}
            )
        raise
    else:
        manifest_path.write_text(
            json.dumps({**manifest, "complete": True}, indent=2) + "\n", encoding="utf-8"
        )
        if live:
            runner.log_run(bench_dir, {**logged, "event": "complete", "calls": calls_made()})
    finally:
        write_report(run_dir, plan, rows)
    return runner.RunResult(run_dir, calls_made())


# The report


def _counts(rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    outcomes = Counter(row["outcome"] for row in rows)
    return {"n": len(rows), **{outcome.value: outcomes[outcome.value] for outcome in Outcome}}


def build_report(plan: SessionPlan, rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Counts from the rows. Nothing here differs between a live run and its replay."""
    by_type = {
        condition: {
            category: _counts(
                [r for r in rows if r["condition"] == condition and r["category"] == category]
            )
            for category in session_data.CATEGORIES
        }
        | {
            "stated": _counts(
                [r for r in rows if r["condition"] == condition and r["category"] != "abstain"]
            )
        }
        for condition in CONDITIONS
    }
    calls: dict[tuple[str, str], Mapping[str, Any]] = {}
    for row in rows:
        calls.setdefault((row["scenario_id"], row["condition"]), row)
    ledger = {
        scenario: [{k: v for k, v in record.items() if k != "usage"} for record in row["ledger"]]
        for (scenario, condition), row in calls.items()
        if condition == LOADED
    }
    updates = [record["usage"] for row in calls.values() for record in row.get("ledger", ())]
    usage = [row["answer_usage"] for row in calls.values()] + updates
    missing = [
        f"{scenario.id} {condition}"
        for scenario in plan.scenarios
        for condition in CONDITIONS
        if (scenario.id, condition) not in calls
    ]
    fake = any(row["answer_provider"] == "fake" for row in rows)
    return {
        **({"watermark": report.FAKE_WATERMARK} if fake else {}),
        "model": plan.model,
        "scenarios": len(plan.scenarios),
        "probes": sum(len(scenario.probes) for scenario in plan.scenarios),
        "complete": not missing,
        "missing": missing,
        "model_calls": sum(entry["calls"] for entry in usage),
        "counts": by_type,
        "contexts": [
            {
                "scenario_id": scenario,
                "condition": condition,
                "tokens": row["context_tokens"],
                "budget_tokens": row["budget_tokens"],
                "over_budget": row["over_budget"],
                "correct": sum(
                    r["outcome"] == "correct"
                    for r in rows
                    if (r["scenario_id"], r["condition"]) == (scenario, condition)
                ),
                "probes": sum(
                    (r["scenario_id"], r["condition"]) == (scenario, condition) for r in rows
                ),
            }
            for (scenario, condition), row in calls.items()
        ],
        "ledger": ledger,
        "failures": [
            {
                key: row[key]
                for key in (
                    "scenario_id",
                    "probe_id",
                    "category",
                    "condition",
                    "outcome",
                    "answer",
                )
            }
            for row in rows
            if row["outcome"] != "correct"
        ],
    }


def _cell(counts: Mapping[str, int]) -> str:
    return f"{counts['correct']}/{counts['n']}" if counts["n"] else "not run"


def _wrongs(counts: Mapping[str, int]) -> str:
    if not counts["n"]:
        return "not run"
    return f"{counts['lost']} / {counts['stale']} / {counts['wrong']}"


def render_markdown(data: Mapping[str, Any]) -> str:
    counts = data["counts"]
    lines = [f"**{data['watermark']}**", ""] if "watermark" in data else []
    lines += [
        "# Cross-session evaluation",
        "",
        f"{data['scenarios']} two-session scenarios, {data['probes']} probes, answerer "
        f"`{data['model']}`, {data['model_calls']} recorded model calls. **Illustrative only:** "
        "no interval is given, because two scenarios are too few for one.",
        "",
        f"`{LOADED}` answers from the facts saved over both sessions; `{ALONE}` from the text of "
        "session 2. A fact stated only in session 1 is not in session 2, so what `session2_only` "
        "scores on those probes follows from the design and is not a finding.",
        "",
    ]
    if not data["complete"]:
        lines += [f"**Incomplete.** Not run: {', '.join(data['missing'])}.", ""]
    lines += ["## Correct answers by probe type", ""]
    lines += report.markdown_table(
        ["Probe type", LOADED, ALONE],
        [
            [_TYPE_NAMES[category], *(_cell(counts[c][category]) for c in CONDITIONS)]
            for category in session_data.CATEGORIES
        ]
        + [["All stated facts", *(_cell(counts[c]["stated"]) for c in CONDITIONS)]],
    )
    lines += [
        "",
        "For a fact never stated, `correct` means the answerer said it was not there. There are "
        "no `full` and `none` runs, so these are plain counts, not the fact recall of "
        "`docs/metric.md`.",
        "",
        "## Lost, stale and wrong",
        "",
    ]
    lines += report.markdown_table(
        ["Probe type", f"{LOADED} (lost / stale / wrong)", f"{ALONE} (lost / stale / wrong)"],
        [
            [_TYPE_NAMES[category], *(_wrongs(counts[c][category]) for c in CONDITIONS)]
            for category in session_data.CATEGORIES
        ],
    )
    lines += ["", "## Contexts", ""]
    lines += report.markdown_table(
        ["Scenario", "Condition", "Context tokens", "Budget", "Correct"],
        [
            [
                entry["scenario_id"],
                entry["condition"],
                str(entry["tokens"]) + (" (cut)" if entry["over_budget"] else ""),
                str(entry["budget_tokens"]),
                f"{entry['correct']}/{entry['probes']}",
            ]
            for entry in data["contexts"]
        ],
    )
    lines += ["", "## Ledger updates", ""]
    lines += report.markdown_table(
        ["Scenario", "Session", "Proposed", "Saved", "Not saved", "Stored facts superseded"],
        [
            [
                scenario,
                str(number),
                str(record["proposed"]),
                str(record["saved"]),
                ", ".join(f"{n} {reason}" for reason, n in record["not_saved"].items()) or "0",
                str(record["superseded_stored_facts"]),
            ]
            for scenario, records in data["ledger"].items()
            for number, record in enumerate(records, start=1)
        ],
    )
    lines += ["", "## Every answer that was not correct", ""]
    lines += report.markdown_table(
        ["Scenario", "Probe", "Condition", "Outcome", "Answer"],
        [
            [
                failure["scenario_id"],
                failure["probe_id"],
                failure["condition"],
                failure["outcome"],
                report.one_cell(failure["answer"]),
            ]
            for failure in data["failures"]
        ],
    )
    return "\n".join(lines) + "\n"


def write_report(run_dir: Path, plan: SessionPlan, rows: Sequence[Mapping[str, Any]]) -> None:
    """`rows.jsonl`, `report.json` and `report.md` of the rows there are."""
    text = "".join(json.dumps(row) + "\n" for row in rows)
    (run_dir / report.ROWS_NAME).write_text(text, encoding="utf-8")
    data = build_report(plan, rows)
    (run_dir / report.JSON_NAME).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    (run_dir / report.MARKDOWN_NAME).write_text(render_markdown(data), encoding="utf-8")
