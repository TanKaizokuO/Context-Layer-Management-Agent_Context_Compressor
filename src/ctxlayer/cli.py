"""Command line entry point. The only module that prints."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from importlib.util import find_spec
from pathlib import Path

from ctxlayer import __version__
from ctxlayer.compressors import base as compressors
from ctxlayer.errors import BudgetError, CtxError, ProviderError
from ctxlayer.eval import dataset, judge, longmemeval, report, runner, session_bench, session_data
from ctxlayer.ledger.model import load_facts
from ctxlayer.ledger.pack import pack
from ctxlayer.providers.anthropic_api import AnthropicProvider
from ctxlayer.providers.base import (
    DEFAULT_JUDGE_MODEL,
    DEFAULT_MODEL,
    ModelProvider,
    ModelRequest,
    ModelResponse,
)
from ctxlayer.providers.budget import CallBudget
from ctxlayer.providers.claude_code import ClaudeCodeProvider, claude_version
from ctxlayer.providers.fake import FakeProvider
from ctxlayer.providers.replay import ReplayProvider
from ctxlayer.tokens import HeuristicCounter, TiktokenCounter
from ctxlayer.types import Budget, Transcript

EXTRAS = {
    "eval": ("tiktoken",),
    "lingua": ("torch", "llmlingua", "transformers"),
    "anthropic": ("anthropic",),
}

TIKTOKEN_CACHE = Path(".cache/tiktoken")  # where `make setup` puts the encoding

DOCTOR_CALLS = 2
DOCTOR_SYSTEM = "You are a connectivity check. Do exactly what the user asks."
DOCTOR_SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


def _describe(label: str, response: ModelResponse) -> str:
    usage = response.usage
    return (
        f"{label}: ok ({response.model}, {usage.input_tokens} in / "
        f"{usage.output_tokens} out tokens, {usage.latency_s:.1f} s)"
    )


def _doctor(args: argparse.Namespace) -> int:
    version = claude_version()
    print(f"ctxlayer: {__version__}")
    print(f"claude CLI: {version or 'not found'}")
    for extra, modules in EXTRAS.items():
        installed = all(find_spec(module) is not None for module in modules)
        print(f"extra {extra}: {'installed' if installed else 'not installed'}")
    if not args.live:
        return 0
    if args.max_calls is None:
        raise CtxError("--live needs --max-calls")
    print(f"live: {DOCTOR_CALLS} calls expected, cap {args.max_calls}")
    if args.max_calls < DOCTOR_CALLS:
        raise CtxError(f"doctor needs {DOCTOR_CALLS} calls; --max-calls is {args.max_calls}")
    provider = CallBudget(ClaudeCodeProvider(), args.max_calls)
    try:
        text = provider.complete(
            ModelRequest(
                DOCTOR_SYSTEM, "Reply with the single word: ok", args.model, tag="doctor-text"
            )
        )
        if not text.text.strip():
            raise ProviderError("the text call returned an empty reply")
        print(_describe("text call", text))
        structured = provider.complete(
            ModelRequest(
                DOCTOR_SYSTEM,
                "Set the field ok to true.",
                args.model,
                schema=DOCTOR_SCHEMA,
                tag="doctor-schema",
            )
        )
        if not isinstance(structured.data, dict) or structured.data.get("ok") is not True:
            raise ProviderError(f"the schema call returned {structured.data!r}")
        print(_describe("schema call", structured))
    finally:
        print(f"calls used: {provider.calls} of {args.max_calls}")
    return 0


def _bench_lint(args: argparse.Namespace) -> int:
    loaded = dataset.load_dataset(args.bench_dir)
    issues = dataset.lint_dataset(loaded)
    for issue in issues:
        print(issue)
    print(f"lint: {len(loaded)} scenarios, {len(issues)} issues")
    return 1 if issues else 0


def _bench_stats(args: argparse.Namespace) -> int:
    loaded = dataset.load_dataset(args.bench_dir)
    sizes = []
    for split, scenario in loaded:
        rendered = dataset.render(scenario)
        sizes.append(rendered.tokens())
        print(
            f"{split:4} {scenario.id:28} {scenario.domain:18} {len(rendered.transcript.turns):3} "
            f"turns {sizes[-1]:5} tokens {len(scenario.probes):2} probes"
        )
    probes = sum(len(scenario.probes) for _, scenario in loaded)
    print(f"transcripts: {len(loaded)}")
    print(f"probes: {probes}")
    print(f"heuristic tokens: {min(sizes)}-{max(sizes)}")
    if (args.bench_dir / dataset.FROZEN_NAME).exists():
        problems = dataset.frozen_mismatches(args.bench_dir)
        print(f"frozen: {'; '.join(problems) if problems else 'hashes match'}")
        return 1 if problems else 0
    print("frozen: not yet")
    return 0


def _bench_freeze(args: argparse.Namespace) -> int:
    print(f"wrote {dataset.freeze(args.bench_dir)}")
    return 0


def _bench_fetch(args: argparse.Namespace) -> int:
    path = longmemeval.fetch(args.cache_dir)
    print(f"dataset: {path} (checksum matches)")
    records = longmemeval.load_records(path)
    ids_path = args.bench_dir / longmemeval.IDS_NAME
    written = longmemeval.sync_ids(ids_path, records)
    print(f"wrote {ids_path}" if written else f"{ids_path}: matches the selection rule")
    counter = HeuristicCounter()
    sizes = [
        counter.count(longmemeval.convert(record).transcript.render())
        for record in longmemeval.select(records)
    ]
    print(f"subset: {len(sizes)} questions, {min(sizes)}-{max(sizes)} heuristic tokens each")
    return 0


def _bench_calibrate(args: argparse.Namespace) -> int:
    calibration = judge.load_calibration(args.bench_dir / judge.CALIBRATION_NAME)
    expected = judge.calls_needed(len(calibration.pairs))
    print(f"expected model calls: {expected}")
    if expected > args.max_calls:
        raise CtxError(f"{expected} model calls expected; --max-calls is {args.max_calls}")
    capped = CallBudget(ClaudeCodeProvider(), args.max_calls)
    provider = ReplayProvider(args.bench_dir / "cassettes", inner=capped)
    try:
        result = judge.calibrate(provider, calibration, model=args.model)
    finally:
        print(f"model calls made: {capped.calls} of {args.max_calls}")
    for mismatch in result.mismatches:
        print(f"{mismatch.id}: expected {mismatch.expected}, got {mismatch.got}")
    print(
        f"agreement: {result.matched}/{result.total} = {result.agreement:.3f} "
        f"(needs {judge.MIN_AGREEMENT:.2f}); recorded in {calibration.path}"
    )
    if not result.passed:
        print("judge not calibrated: LongMemEval is reported as not scored")
        return 1
    return 0


def _compress(args: argparse.Namespace) -> int:
    spec = compressors.spec_for(args.compressor)
    transcript = Transcript.load(args.file)
    budget = Budget(args.budget)
    counter = HeuristicCounter()
    fits = counter.count("\n".join([*args.pin, transcript.render()])) <= budget.max_tokens
    calls = 0 if fits else spec.calls(transcript, counter)
    provider: ModelProvider | None = None
    if calls:
        print(f"expected model calls: {calls}", file=sys.stderr)
        if args.max_calls is None:
            raise CtxError(f"{args.compressor} calls a model; it needs --max-calls")
        if calls > args.max_calls:
            raise CtxError(f"{calls} model calls expected; --max-calls is {args.max_calls}")
        provider = CallBudget(ClaudeCodeProvider(), args.max_calls)
    resources = compressors.Resources(counter, provider, args.model, args.seed)
    result = spec.factory(resources).compress(transcript, budget, pins=args.pin)
    if result.text:
        print(result.text, end="" if result.text.endswith("\n") else "\n")
    note = (
        f"{result.source_tokens} source tokens, {result.output_tokens} in the packet, "
        f"dropped or cut: {len(result.dropped)}"
    )
    print("; ".join([note, *result.warnings]), file=sys.stderr)
    return 0


def _pack(args: argparse.Namespace) -> int:
    counter = HeuristicCounter()
    frame = compressors.Frame("\n".join(args.pin), Budget(args.budget), counter)
    if not frame.fits(""):
        raise BudgetError(
            f"pins take {counter.count(frame.header)} tokens; the budget is {args.budget}"
        )
    packet = pack(load_facts(args.facts), Transcript.load(args.source), frame.fits)
    text = frame.join(packet.text)
    if text:
        print(text, end="" if text.endswith("\n") else "\n")
    for item in packet.dropped:
        print(f"dropped {item.id} ({item.reason}): {' '.join(item.text.split())}", file=sys.stderr)
    for warning in packet.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    print(
        f"{counter.count(text)} tokens in the packet, facts dropped: {len(packet.dropped)}; "
        "facts that were never extracted cannot be listed",
        file=sys.stderr,
    )
    return 0


# `memory` needs a POSIX system, so it is imported only when a session command runs.


def _session_save(args: argparse.Namespace) -> int:
    from ctxlayer.memory import sessions

    facts, supersedes = sessions.read_save_file(args.facts)
    saved = sessions.open_sessions().save(
        args.name, facts, Transcript.load(args.source), supersedes
    )
    for line in saved.lines():
        print(line, file=sys.stderr)
    return 0


def _session_load(args: argparse.Namespace) -> int:
    from ctxlayer.memory import sessions

    loaded = sessions.open_sessions().load(args.name, Budget(args.budget), ids=args.ids)
    print(loaded.text)
    for line in loaded.lines():
        print(line, file=sys.stderr)
    return 0


def _session_list(args: argparse.Namespace) -> int:
    from ctxlayer.memory import sessions

    for summary in sessions.open_sessions().summaries():
        print(summary.line())
    return 0


def _session_delete(args: argparse.Namespace) -> int:
    from ctxlayer.memory import sessions

    sessions.open_sessions().delete(args.name)
    print(f"deleted session {args.name}")
    return 0


def _benchmark_counter() -> TiktokenCounter:
    if TIKTOKEN_CACHE.is_dir():
        os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(TIKTOKEN_CACHE.resolve()))
    return TiktokenCounter()


def _split_list(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def _bench_run(args: argparse.Namespace) -> int:
    try:
        budgets = tuple(float(part) for part in _split_list(args.budgets))
    except ValueError:
        raise CtxError(f"--budgets takes numbers, comma separated: {args.budgets!r}") from None
    config = runner.RunConfig(
        split=args.split,
        compressors=tuple(_split_list(args.compressors)),
        budgets=budgets,
        provider=args.provider,
        model=args.model,
        seed=args.seed,
    )
    counter = _benchmark_counter()
    plan = runner.build_plan(config, args.bench_dir, counter, args.cache_dir)
    if args.dry_run:
        for line in plan.describe():
            print(line)
        return 0
    inner: ModelProvider | None = None
    version = None
    if args.provider == "fake":
        inner = FakeProvider(runner.offline_model(plan))
    elif args.provider == "claude-code":
        inner = ClaudeCodeProvider()
        version = claude_version()
    elif args.provider == "anthropic":
        inner = AnthropicProvider()
    result = runner.run(
        plan,
        inner=inner,
        counter=counter,
        bench_dir=args.bench_dir,
        echo=print,
        results_dir=args.results_dir,
        max_calls=args.max_calls,
        run_id=args.run_id,
        cassette_dir=args.cassettes,
        cli_version=version,
        rerun_reason=args.rerun_reason,
    )
    print(f"model calls made: {result.calls}")
    print(f"wrote {report.write(result.run_dir, args.bench_dir)}")
    return 0


def _bench_freeze_sessions(args: argparse.Namespace) -> int:
    print(f"wrote {session_data.freeze(args.bench_dir)}")
    return 0


def _bench_sessions(args: argparse.Namespace) -> int:
    counter = _benchmark_counter()
    plan = session_bench.build_plan(args.bench_dir, counter, args.provider, args.model)
    if args.dry_run:
        for line in plan.describe():
            print(line)
        return 0
    inner: ModelProvider | None = None
    version = None
    if args.provider == "fake":
        inner = FakeProvider(session_bench.scripted_model(plan))
    elif args.provider == "claude-code":
        inner = ClaudeCodeProvider()
        version = claude_version()
    elif args.provider == "anthropic":
        inner = AnthropicProvider()
    result = session_bench.run(
        plan,
        inner=inner,
        counter=counter,
        bench_dir=args.bench_dir,
        echo=print,
        results_dir=args.results_dir,
        max_calls=args.max_calls,
        run_id=args.run_id,
        cassette_dir=args.cassettes,
        cli_version=version,
        rerun_reason=args.rerun_reason,
    )
    print(f"model calls made: {result.calls}")
    print(f"wrote {result.run_dir / report.MARKDOWN_NAME}")
    return 0


def _bench_report(args: argparse.Namespace) -> int:
    write = report.publish if args.publish else report.write
    print(f"wrote {write(args.run_dir, args.bench_dir)}")
    return 0


def _bench_tradeoff(args: argparse.Namespace) -> int:
    print(f"wrote {report.write_tradeoff(args.bench_dir)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ctxlayer",
        description="Compress an agent transcript to a token budget and measure what survived.",
    )
    parser.add_argument("--version", action="version", version=f"ctxlayer {__version__}")
    commands = parser.add_subparsers(title="commands", metavar="COMMAND")
    doctor = commands.add_parser("doctor", help="check the Claude CLI and installed extras")
    doctor.add_argument("--live", action="store_true", help="make one text and one schema call")
    doctor.add_argument("--max-calls", type=int, help="cap on model calls; needed with --live")
    doctor.add_argument("--model", default=DEFAULT_MODEL, help="default: %(default)s")
    doctor.set_defaults(handler=_doctor)
    compress = commands.add_parser("compress", help="compress a transcript to a token budget")
    compress.add_argument("file", type=Path, help=".jsonl turns, or plain text")
    compress.add_argument(
        "--with",
        dest="compressor",
        required=True,
        help=f"one of: {', '.join(sorted(compressors.REGISTRY))}",
    )
    compress.add_argument("--budget", type=int, required=True, help="tokens, heuristic count")
    compress.add_argument(
        "--pin", action="append", default=[], help="text kept word for word; repeatable"
    )
    compress.add_argument("--max-calls", type=int, help="cap on model calls, if any are made")
    compress.add_argument("--model", default=DEFAULT_MODEL, help="default: %(default)s")
    compress.add_argument("--seed", type=int, default=compressors.DEFAULT_SEED)
    compress.set_defaults(handler=_compress)
    packer = commands.add_parser("pack", help="check a facts file and pack it, with no model")
    packer.add_argument("--facts", type=Path, required=True, help='a {"facts": [...]} JSON file')
    packer.add_argument("--source", type=Path, required=True, help="the transcript the facts cite")
    packer.add_argument("--budget", type=int, required=True, help="tokens, heuristic count")
    packer.add_argument(
        "--pin", action="append", default=[], help="text kept word for word; repeatable"
    )
    packer.set_defaults(handler=_pack)
    session = commands.add_parser(
        "session", help="keep verified facts across sessions, in $CTXLAYER_HOME"
    )
    verbs = session.add_subparsers(title="actions", metavar="ACTION", required=True)
    save = verbs.add_parser("save", help="check a facts file and merge it into a session")
    save.add_argument("name", help="a-z, 0-9 and '-', up to 64 characters")
    save.add_argument("--facts", type=Path, required=True, help='a {"facts": [...]} JSON file')
    save.add_argument("--source", type=Path, required=True, help="the transcript the facts cite")
    save.set_defaults(handler=_session_save)
    load = verbs.add_parser("load", help="print a session's facts as stored data")
    load.add_argument("name")
    load.add_argument("--budget", type=int, required=True, help="tokens, heuristic count")
    load.add_argument("--ids", action="store_true", help="end each line with its fact ids")
    load.set_defaults(handler=_session_load)
    verbs.add_parser("list", help="show the saved sessions").set_defaults(handler=_session_list)
    delete = verbs.add_parser("delete", help="delete a saved session")
    delete.add_argument("name")
    delete.set_defaults(handler=_session_delete)
    bench = commands.add_parser("bench", help="check, run and report the benchmark")
    actions = bench.add_subparsers(title="actions", metavar="ACTION", required=True)
    for name, handler, text in (
        ("lint", _bench_lint, "check every scenario"),
        ("stats", _bench_stats, "show sizes, probe counts and frozen state"),
        ("freeze", _bench_freeze, "write FROZEN.json"),
    ):
        action = actions.add_parser(name, help=text)
        action.add_argument(
            "--bench-dir", type=Path, default=Path("bench"), help="default: %(default)s"
        )
        action.set_defaults(handler=handler)
    run = actions.add_parser("run", help="run conditions and write rows and a report")
    run.add_argument("--split", choices=runner.SPLITS, required=True)
    run.add_argument("--compressors", required=True, help="comma separated")
    run.add_argument(
        "--budgets", default="0.25,0.10", help="fractions of the source; default: %(default)s"
    )
    run.add_argument("--provider", choices=runner.PROVIDERS, required=True)
    run.add_argument("--max-calls", type=int, help="cap on live calls; needed for a live provider")
    run.add_argument("--dry-run", action="store_true", help="print the plan and call nothing")
    run.add_argument("--model", default=DEFAULT_MODEL, help="default: %(default)s")
    run.add_argument("--seed", type=int, default=compressors.DEFAULT_SEED)
    run.add_argument("--run-id", help="default: derived from the settings, so a rerun resumes")
    run.add_argument("--results-dir", type=Path, help="default: <bench-dir>/results")
    run.add_argument(
        "--cassettes",
        type=Path,
        help="default: <bench-dir>/cassettes, or cassettes-longmemeval for that split; "
        "inside the run for the fake provider",
    )
    run.add_argument(
        "--cache-dir",
        type=Path,
        default=longmemeval.CACHE_DIR,
        help="the LongMemEval download of `bench fetch`; default: %(default)s",
    )
    run.add_argument(
        "--rerun-reason",
        help="why held-out data is run live again; goes into <bench-dir>/test_runs.jsonl",
    )
    run.set_defaults(handler=_bench_run)
    cross = actions.add_parser("sessions", help="run the cross-session evaluation")
    cross.add_argument("--provider", choices=runner.PROVIDERS, required=True)
    cross.add_argument("--max-calls", type=int, help="cap on live calls over all starts of the run")
    cross.add_argument("--dry-run", action="store_true", help="print the plan and call nothing")
    cross.add_argument("--model", default=DEFAULT_MODEL, help="default: %(default)s")
    cross.add_argument("--run-id", help="default: sessions-<provider>")
    cross.add_argument("--results-dir", type=Path, help="default: <bench-dir>/results")
    cross.add_argument(
        "--cassettes",
        type=Path,
        help="default: <bench-dir>/cassettes; inside the run for the fake provider",
    )
    cross.add_argument(
        "--rerun-reason",
        help="why the scenarios are run live again; goes into <bench-dir>/test_runs.jsonl",
    )
    cross.set_defaults(handler=_bench_sessions)
    refreeze = actions.add_parser(
        "freeze-sessions", help="write the sessions section of FROZEN.json"
    )
    refreeze.set_defaults(handler=_bench_freeze_sessions)
    show = actions.add_parser("report", help="write the report of a finished run again")
    show.add_argument("run_dir", type=Path, help="the directory holding rows.jsonl")
    show.add_argument(
        "--publish",
        action="store_true",
        help="copy the run to <bench-dir>/results/tier1 (or tier2) and write its report there",
    )
    show.set_defaults(handler=_bench_report)
    merge = actions.add_parser("tradeoff", help="merge tier 1 and tier 2 into one table")
    merge.add_argument("--bench-dir", type=Path, default=Path("bench"), help="default: %(default)s")
    merge.set_defaults(handler=_bench_tradeoff)
    fetch = actions.add_parser("fetch", help="download LongMemEval and check the subset ids")
    fetch.add_argument(
        "--cache-dir",
        type=Path,
        default=Path(".cache/longmemeval"),
        help="default: %(default)s",
    )
    fetch.add_argument("--bench-dir", type=Path, default=Path("bench"), help="default: %(default)s")
    fetch.set_defaults(handler=_bench_fetch)
    calibrate = actions.add_parser("calibrate", help="check the judge on pairs with known labels")
    calibrate.add_argument("--max-calls", type=int, required=True, help="cap on live calls")
    calibrate.add_argument("--model", default=DEFAULT_JUDGE_MODEL, help="default: %(default)s")
    calibrate.add_argument(
        "--bench-dir", type=Path, default=Path("bench"), help="default: %(default)s"
    )
    calibrate.set_defaults(handler=_bench_calibrate)
    for action in (run, show, cross, refreeze):
        action.add_argument(
            "--bench-dir", type=Path, default=Path("bench"), help="default: %(default)s"
        )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 0
    try:
        return int(handler(args))
    except CtxError as error:
        print(f"ctxlayer: {' '.join(str(error).split())}", file=sys.stderr)
        return 2
