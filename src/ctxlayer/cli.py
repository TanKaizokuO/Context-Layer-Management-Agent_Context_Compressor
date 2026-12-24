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
from ctxlayer.errors import CtxError, ProviderError
from ctxlayer.eval import dataset, report, runner
from ctxlayer.providers.base import DEFAULT_MODEL, ModelProvider, ModelRequest, ModelResponse
from ctxlayer.providers.budget import CallBudget
from ctxlayer.providers.claude_code import ClaudeCodeProvider, claude_version
from ctxlayer.providers.fake import FakeProvider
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
    plan = runner.build_plan(config, args.bench_dir, counter)
    if args.dry_run:
        for line in plan.describe():
            print(line)
        return 0
    inner: ModelProvider | None = None
    version = None
    if args.provider == "fake":
        inner = FakeProvider(runner.lookup_answerer(plan))
    elif args.provider == "claude-code":
        inner = ClaudeCodeProvider()
        version = claude_version()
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
    )
    print(f"model calls made: {result.calls}")
    print(f"wrote {report.write(result.run_dir, args.bench_dir)}")
    return 0


def _bench_report(args: argparse.Namespace) -> int:
    print(f"wrote {report.write(args.run_dir, args.bench_dir)}")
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
    run.add_argument("--split", choices=tuple(dataset.SPLITS), required=True)
    run.add_argument("--compressors", required=True, help="comma separated")
    run.add_argument(
        "--budgets", default="0.25,0.10", help="fractions of the source; default: %(default)s"
    )
    run.add_argument("--provider", choices=runner.PROVIDERS, required=True)
    run.add_argument("--max-calls", type=int, help="cap on live calls; needed for claude-code")
    run.add_argument("--dry-run", action="store_true", help="print the plan and call nothing")
    run.add_argument("--model", default=DEFAULT_MODEL, help="default: %(default)s")
    run.add_argument("--seed", type=int, default=compressors.DEFAULT_SEED)
    run.add_argument("--run-id", help="default: derived from the settings, so a rerun resumes")
    run.add_argument("--results-dir", type=Path, help="default: <bench-dir>/results")
    run.add_argument(
        "--cassettes",
        type=Path,
        help="default: <bench-dir>/cassettes; inside the run for the fake provider",
    )
    run.set_defaults(handler=_bench_run)
    show = actions.add_parser("report", help="write the report of a finished run again")
    show.add_argument("run_dir", type=Path, help="the directory holding rows.jsonl")
    show.set_defaults(handler=_bench_report)
    for action in (run, show):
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
