"""Command line entry point. The only module that prints."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from importlib.util import find_spec
from pathlib import Path

from ctxlayer import __version__
from ctxlayer.errors import CtxError, ProviderError
from ctxlayer.eval import dataset
from ctxlayer.providers.base import DEFAULT_MODEL, ModelRequest, ModelResponse
from ctxlayer.providers.budget import CallBudget
from ctxlayer.providers.claude_code import ClaudeCodeProvider, claude_version

EXTRAS = {
    "eval": ("tiktoken",),
    "lingua": ("torch", "llmlingua", "transformers"),
    "anthropic": ("anthropic",),
}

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
    bench = commands.add_parser("bench", help="check and freeze the synthetic benchmark")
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
