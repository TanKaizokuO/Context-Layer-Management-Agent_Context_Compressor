"""Check a facts file against its source and print the packet. No model, nothing to install.

    python3 ctx.py pack --facts facts.json --source source.jsonl --budget 500

Needs Python 3.11 or newer and the `ctxlayer/` directory beside this file, which is a generated
copy of the modules in the `ctxlayer` project.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

# `python3 -I` leaves the script's own directory off the import path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ctxlayer.errors import BudgetError, CtxError, TranscriptError  # noqa: E402
from ctxlayer.ledger.model import load_facts  # noqa: E402
from ctxlayer.ledger.pack import pack  # noqa: E402
from ctxlayer.tokens import HeuristicCounter  # noqa: E402
from ctxlayer.types import Budget, Transcript  # noqa: E402


def _pack(args: argparse.Namespace) -> None:
    counter = HeuristicCounter()
    budget = Budget(args.budget)
    header = "\n".join(args.pin)

    def join(body: str) -> str:
        return "\n".join(part for part in (header, body) if part)

    def fits(body: str) -> bool:
        return counter.count(join(body)) <= budget.max_tokens

    if not fits(""):
        raise BudgetError(
            f"pins take {counter.count(header)} tokens; the budget is {budget.max_tokens}"
        )
    source = Transcript.load(args.source)
    if not source.turns:
        raise TranscriptError(f"{args.source} has no text to check the facts against")
    packet = pack(load_facts(args.facts), source, fits)
    text = join(packet.text)
    if text:
        sys.stdout.write(text if text.endswith("\n") else f"{text}\n")
    for item in packet.dropped:
        sys.stderr.write(f"dropped {item.id} ({item.reason}): {' '.join(item.text.split())}\n")
    for warning in packet.warnings:
        sys.stderr.write(f"warning: {warning}\n")
    sys.stderr.write(
        f"{counter.count(text)} tokens in the packet, facts dropped: {len(packet.dropped)}; "
        "facts that were never extracted cannot be listed\n"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ctx.py", description="Pack verified facts.")
    commands = parser.add_subparsers(metavar="COMMAND", required=True)
    packer = commands.add_parser("pack", help="check a facts file and pack it, with no model")
    packer.add_argument("--facts", type=Path, required=True, help='a {"facts": [...]} JSON file')
    packer.add_argument("--source", type=Path, required=True, help="the file the facts cite")
    packer.add_argument("--budget", type=int, required=True, help="tokens, as UTF-8 bytes / 4")
    packer.add_argument(
        "--pin", action="append", default=[], help="text kept word for word; repeatable"
    )
    packer.set_defaults(handler=_pack)
    args = parser.parse_args(argv)
    try:
        args.handler(args)
    except CtxError as error:
        sys.stderr.write(f"ctx.py: {' '.join(str(error).split())}\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
