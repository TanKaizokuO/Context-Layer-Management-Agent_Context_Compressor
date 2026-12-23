"""Command line entry point. The only module that prints."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from importlib.util import find_spec

from ctxlayer import __version__
from ctxlayer.errors import CtxError, ProviderError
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
